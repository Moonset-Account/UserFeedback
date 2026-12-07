// Package pseudorot implements an issuing-side library for versioned,
// HMAC-based login pseudonyms with per-group key separation and
// two-phase rotation (pre-generation followed by group confirmation).
//
// All identifiers (tenant, subject, group) are variable-length byte
// strings. Tuple inputs are encoded with unambiguous length prefixes so
// that different tuples can never share an encoding.
package pseudorot

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"sort"
	"sync"
	"time"
)

// MinKeyLen is the minimum accepted group HMAC key length in bytes.
const MinKeyLen = 16

// PseudonymLen is the length in bytes of every derived pseudonym
// (HMAC-SHA256 output).
const PseudonymLen = sha256.Size

// Domain separators make HMAC inputs used for different purposes
// distinguishable even if their encoded field tuples happen to collide.
const (
	domainPseudonym byte = 0x01 // pseudonym derivation
	domainConfirm   byte = 0x02 // confirmation token authentication
)

// Sentinel errors. Callers can compare with errors.Is.
var (
	ErrEmptyGroupID    = errors.New("pseudorot: group id is empty")
	ErrKeyTooShort     = errors.New("pseudorot: key shorter than MinKeyLen")
	ErrGroupExists     = errors.New("pseudorot: group already exists")
	ErrUnknownGroup    = errors.New("pseudorot: unknown group")
	ErrEmptySystemID   = errors.New("pseudorot: system id is empty")
	ErrUnknownSystem   = errors.New("pseudorot: unknown system")
	ErrSystemInGroup   = errors.New("pseudorot: system already attached to a group")
	ErrNoGroups        = errors.New("pseudorot: no groups registered")
	ErrNoIdentities    = errors.New("pseudorot: no identities registered")
	ErrUnknownRotation = errors.New("pseudorot: unknown rotation id")
	ErrInvalidToken    = errors.New("pseudorot: malformed confirmation token")
	ErrTokenAuth       = errors.New("pseudorot: confirmation token authentication failed")
	ErrUnknownIdentity = errors.New("pseudorot: identity was not registered when the rotation was pre-generated")
)

// encodeField appends a length-prefixed copy of b to dst. The 8-byte
// big-endian length makes the encoding of a sequence of variable-length
// fields unambiguous: byte concatenations of different tuples can never
// produce the same output.
func encodeField(dst, b []byte) []byte {
	var lenBuf [8]byte
	binary.BigEndian.PutUint64(lenBuf[:], uint64(len(b)))
	dst = append(dst, lenBuf[:]...)
	return append(dst, b...)
}

// encodeTuple returns the unambiguous length-prefixed encoding of fields.
func encodeTuple(fields ...[]byte) []byte {
	buf := make([]byte, 0, 8*len(fields))
	for _, f := range fields {
		buf = encodeField(buf, f)
	}
	return buf
}

// hmacSHA256 computes HMAC-SHA256(key, data).
func hmacSHA256(key, data []byte) []byte {
	mac := hmac.New(sha256.New, key)
	mac.Write(data)
	return mac.Sum(nil)
}

// derivePseudonym deterministically derives a pseudonym for identity
// (tenant, subject) in groupID at version v using groupKey.
//
// Input layout (every variable-length field length-prefixed):
//
//	domainPseudonym || enc(groupID) || enc(tenant) || enc(subject) || be64(version)
//
// Derivation is a pure function: the same inputs always produce the same
// pseudonym, and importing the same confirmation repeatedly therefore
// yields the same resulting state.
func derivePseudonym(groupKey, groupID, tenant, subject []byte, v uint64) []byte {
	var vBuf [8]byte
	binary.BigEndian.PutUint64(vBuf[:], v)

	buf := make([]byte, 0, 1+8*3+len(groupID)+len(tenant)+len(subject)+8)
	buf = append(buf, domainPseudonym)
	buf = encodeField(buf, groupID)
	buf = encodeField(buf, tenant)
	buf = encodeField(buf, subject)
	buf = append(buf, vBuf[:]...)
	return hmacSHA256(groupKey, buf)
}

// identity is one registered (tenant, subject) login.
type identity struct {
	tenant  []byte
	subject []byte
}

// groupState holds all per-group state.
type groupState struct {
	id             []byte
	key            []byte
	primaryVersion uint64 // version currently used for new logins
	lastApplied    uint64 // rotation id of the last applied rotation (0 = none)
	systems        map[string]bool
	// systemsJoin records, per attached system, the first rotation id
	// whose migration entries the system is allowed to see. Entries of
	// rotations applied before the system joined are hidden.
	systemsJoin map[string]uint64
	rotationIDs []uint64         // rotation ids that touched this group, in order
	history     []MigrationEntry // visible old->new mappings, in application order
}

// rotationState is a pre-generated rotation.
type rotationState struct {
	id            uint64
	groupID       []byte
	targetVersion uint64
	createdAt     time.Time
	// candidates maps identity key -> pre-generated successor pseudonym.
	// The identity set is fixed at pre-generation time; an identity
	// registered afterwards is intentionally absent.
	candidates map[string][]byte
	// idents keeps the ordered (tenant, subject) pairs captured at
	// pre-generation time, so confirmations stay reproducible.
	idents  []identity
	applied bool
}

// Issuer is the issuing-side rotation manager. It is safe for concurrent
// use: every exported method takes the mutex (RLock for pure reads).
type Issuer struct {
	mu         sync.RWMutex
	groups     map[string]*groupState
	systems    map[string]string // system id -> group id
	idents     []identity        // registration order
	identIndex map[string]int    // identity key -> position in idents
	rotations  map[string]*rotationState
	nextRotID  uint64
}

// NewIssuer creates an empty Issuer.
func NewIssuer() *Issuer {
	return &Issuer{
		groups:     make(map[string]*groupState),
		systems:    make(map[string]string),
		identIndex: make(map[string]int),
		rotations:  make(map[string]*rotationState),
		nextRotID:  1,
	}
}

// identityKey returns the map key identifying an identity.
func identityKey(tenant, subject []byte) string {
	return string(encodeTuple(tenant, subject))
}

// sortedGroupKeys returns group ids in deterministic (bytewise) order.
func sortedGroupKeys(m map[string]*groupState) [][]byte {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	out := make([][]byte, len(keys))
	for i, k := range keys {
		out[i] = []byte(k)
	}
	return out
}

func copyBytes(b []byte) []byte {
	if b == nil {
		return nil
	}
	c := make([]byte, len(b))
	copy(c, b)
	return c
}

// AddGroup registers a site group with its own HMAC key.
func (iss *Issuer) AddGroup(groupID, key []byte) error {
	if len(groupID) == 0 {
		return ErrEmptyGroupID
	}
	if len(key) < MinKeyLen {
		return ErrKeyTooShort
	}
	iss.mu.Lock()
	defer iss.mu.Unlock()

	gid := string(groupID)
	if _, ok := iss.groups[gid]; ok {
		return ErrGroupExists
	}
	iss.groups[gid] = &groupState{
		id:          copyBytes(groupID),
		key:         copyBytes(key),
		systems:     make(map[string]bool),
		systemsJoin: make(map[string]uint64),
	}
	return nil
}

// AttachSystem attaches a business system to the group whose
// pseudonyms it is allowed to use. A system belongs to exactly one group.
func (iss *Issuer) AttachSystem(systemID, groupID []byte) error {
	if len(systemID) == 0 {
		return ErrEmptySystemID
	}
	iss.mu.Lock()
	defer iss.mu.Unlock()

	sid := string(systemID)
	if _, ok := iss.systems[sid]; ok {
		return ErrSystemInGroup
	}
	g, ok := iss.groups[string(groupID)]
	if !ok {
		return fmt.Errorf("%w: %q", ErrUnknownGroup, groupID)
	}
	iss.systems[sid] = string(g.id)
	g.systems[sid] = true
	// Attaching mid-life only grants visibility to rotations applied
	// from the next pre-generated rotation onwards.
	g.systemsJoin[sid] = iss.nextRotID
	return nil
}

// RegisterIdentity registers a login identified by (tenant, subject).
// Registering the same pair twice is a no-op.
func (iss *Issuer) RegisterIdentity(tenant, subject []byte) error {
	iss.mu.Lock()
	defer iss.mu.Unlock()

	key := identityKey(tenant, subject)
	if _, ok := iss.identIndex[key]; ok {
		return nil
	}
	iss.identIndex[key] = len(iss.idents)
	iss.idents = append(iss.idents, identity{
		tenant:  copyBytes(tenant),
		subject: copyBytes(subject),
	})
	return nil
}

// BeginRotation pre-generates a successor pseudonym for every registered
// identity in every group. Nothing becomes primary until the affected
// group confirms its rotation, so two rotations may be open concurrently
// and confirmed in any order.
//
// Returns the new rotation id. Candidate values are frozen at this point:
// identities or groups added afterwards are not part of the rotation.
func (iss *Issuer) BeginRotation(now time.Time) (uint64, error) {
	iss.mu.Lock()
	defer iss.mu.Unlock()

	if len(iss.groups) == 0 {
		return 0, ErrNoGroups
	}
	if len(iss.idents) == 0 {
		return 0, ErrNoIdentities
	}

	rid := iss.nextRotID
	iss.nextRotID++

	for _, gid := range sortedGroupKeys(iss.groups) {
		g := iss.groups[string(gid)]
		target := g.primaryVersion + 1

		rs := &rotationState{
			id:            rid,
			groupID:       copyBytes(gid),
			targetVersion: target,
			createdAt:     now,
			candidates:    make(map[string][]byte, len(iss.idents)),
		}
		for _, id := range iss.idents {
			p := derivePseudonym(g.key, gid, id.tenant, id.subject, target)
			key := identityKey(id.tenant, id.subject)
			rs.candidates[key] = p
			rs.idents = append(rs.idents, identity{
				tenant:  copyBytes(id.tenant),
				subject: copyBytes(id.subject),
			})
		}
		// One rotation id fans out into one per-group rotation state;
		// the global map keeps exactly one entry per (rotation, group).
		iss.rotations[rotationMapKey(rid, gid)] = rs
		g.rotationIDs = append(g.rotationIDs, rid)
	}
	return rid, nil
}

// rotationMapKey namespaces per-group rotation states inside the global
// rotation map, since one rotation id fans out to every group.
func rotationMapKey(rid uint64, gid []byte) string {
	return fmt.Sprintf("%d/%s", rid, gid)
}

// Confirmation is an authenticated group confirmation record. Its token
// is self-describing and authenticates itself with the group key, which
// makes repeated imports of the same record produce identical results.
type Confirmation struct {
	GroupID    []byte
	RotationID uint64
	Token      []byte
}

// token layout:
//
//	body  = enc(groupID) || be64(rotationID)
//	token = body || HMAC(groupKey, domainConfirm || body)
func buildConfirmToken(groupKey, groupID []byte, rotationID uint64) []byte {
	var rBuf [8]byte
	binary.BigEndian.PutUint64(rBuf[:], rotationID)

	body := make([]byte, 0, 8+len(groupID)+8)
	body = encodeField(body, groupID)
	body = append(body, rBuf[:]...)

	macInput := make([]byte, 0, 1+len(body))
	macInput = append(macInput, domainConfirm)
	macInput = append(macInput, body...)
	tag := hmacSHA256(groupKey, macInput)

	token := make([]byte, 0, len(body)+len(tag))
	token = append(token, body...)
	token = append(token, tag...)
	return token
}

// parseConfirmToken splits a token into body and tag without trusting it.
func parseConfirmToken(token []byte) (body, tag []byte, err error) {
	if len(token) < 8+sha256.Size {
		return nil, nil, ErrInvalidToken
	}
	split := len(token) - sha256.Size
	body, tag = token[:split], token[split:]

	// Validate that body starts with a self-consistent length-prefixed
	// group id followed by an 8-byte rotation id.
	if len(body) < 8 {
		return nil, nil, ErrInvalidToken
	}
	n := binary.BigEndian.Uint64(body[:8])
	if n > uint64(len(body)-8) || len(body) != int(8+n+8) {
		return nil, nil, ErrInvalidToken
	}
	return body, tag, nil
}

// ExportConfirmation produces an authenticated confirmation record for a
// pre-generated rotation of one group. The rotation does not need to have
// been applied locally; the record only certifies that this group
// confirms this rotation id.
func (iss *Issuer) ExportConfirmation(groupID []byte, rotationID uint64) (Confirmation, error) {
	iss.mu.RLock()
	defer iss.mu.RUnlock()

	g, ok := iss.groups[string(groupID)]
	if !ok {
		return Confirmation{}, fmt.Errorf("%w: %q", ErrUnknownGroup, groupID)
	}
	if _, ok := iss.rotations[rotationMapKey(rotationID, g.id)]; !ok {
		return Confirmation{}, fmt.Errorf("%w: id %d for group %q", ErrUnknownRotation, rotationID, groupID)
	}
	token := buildConfirmToken(g.key, g.id, rotationID)
	return Confirmation{
		GroupID:    copyBytes(g.id),
		RotationID: rotationID,
		Token:      token,
	}, nil
}

// ConfirmResult describes the outcome of a confirmation.
type ConfirmResult struct {
	// Applied is true when this confirmation advanced the group's
	// primary version. It is false for idempotent re-imports and for
	// stale confirmations whose rotation can no longer become primary.
	Applied bool
	// Idempotent is true when the same rotation had already been applied.
	Idempotent bool
	// Stale is true when the rotation is older than the group's current
	// primary version; such a confirmation can never roll the version back.
	Stale          bool
	GroupID        []byte
	RotationID     uint64
	PrimaryVersion uint64
}

// applyLocked applies a rotation to its group. The caller must hold
// iss.mu and have validated the rotation against the group.
//
// A rotation advances the group only when:
//   - it has not been applied yet, and
//   - no later rotation has been applied (rotationID > group.lastApplied),
//     and
//   - its pre-generated target version is exactly primaryVersion+1.
func (iss *Issuer) applyLocked(rs *rotationState) *ConfirmResult {
	g := iss.groups[string(rs.groupID)]

	if rs.applied {
		return &ConfirmResult{
			Applied:        true,
			Idempotent:     true,
			GroupID:        copyBytes(g.id),
			RotationID:     rs.id,
			PrimaryVersion: g.primaryVersion,
		}
	}
	if rs.id <= g.lastApplied || rs.targetVersion != g.primaryVersion+1 {
		// Old confirmation arriving late: the primary version never
		// moves backwards.
		return &ConfirmResult{
			Applied:        false,
			Stale:          true,
			GroupID:        copyBytes(g.id),
			RotationID:     rs.id,
			PrimaryVersion: g.primaryVersion,
		}
	}

	oldVersion := g.primaryVersion
	for _, id := range rs.idents {
		key := identityKey(id.tenant, id.subject)
		newP, ok := rs.candidates[key]
		if !ok {
			// Defensive: candidates are populated for every captured
			// identity, so this should be unreachable.
			return &ConfirmResult{
				Applied:        false,
				Stale:          true,
				GroupID:        copyBytes(g.id),
				RotationID:     rs.id,
				PrimaryVersion: g.primaryVersion,
			}
		}
		oldP := derivePseudonym(g.key, g.id, id.tenant, id.subject, oldVersion)
		g.history = append(g.history, MigrationEntry{
			Tenant:       copyBytes(id.tenant),
			Subject:      copyBytes(id.subject),
			FromVersion:  oldVersion,
			ToVersion:    rs.targetVersion,
			RotationID:   rs.id,
			OldPseudonym: copyBytes(oldP),
			NewPseudonym: copyBytes(newP),
		})
	}

	g.primaryVersion = rs.targetVersion
	g.lastApplied = rs.id
	rs.applied = true

	return &ConfirmResult{
		Applied:        true,
		GroupID:        copyBytes(g.id),
		RotationID:     rs.id,
		PrimaryVersion: g.primaryVersion,
	}
}

// Confirm applies a locally pre-generated rotation to a group without
// requiring an exported token. The same monotonicity rules as
// ImportConfirmation apply.
func (iss *Issuer) Confirm(groupID []byte, rotationID uint64) (*ConfirmResult, error) {
	iss.mu.Lock()
	defer iss.mu.Unlock()

	g, ok := iss.groups[string(groupID)]
	if !ok {
		return nil, fmt.Errorf("%w: %q", ErrUnknownGroup, groupID)
	}
	rs, ok := iss.rotations[rotationMapKey(rotationID, g.id)]
	if !ok {
		return nil, fmt.Errorf("%w: id %d for group %q", ErrUnknownRotation, rotationID, groupID)
	}
	return iss.applyLocked(rs), nil
}

// ImportConfirmation authenticates and imports a confirmation record.
// Importing the same record repeatedly is idempotent: the first import
// that applies the rotation advances the version, later imports report
// Idempotent and leave the state untouched. A stale record never rolls
// the primary version back.
func (iss *Issuer) ImportConfirmation(c Confirmation) (*ConfirmResult, error) {
	iss.mu.Lock()
	defer iss.mu.Unlock()

	g, ok := iss.groups[string(c.GroupID)]
	if !ok {
		return nil, fmt.Errorf("%w: %q", ErrUnknownGroup, c.GroupID)
	}

	body, tag, err := parseConfirmToken(c.Token)
	if err != nil {
		return nil, err
	}

	// Recompute the token from the authenticated body and verify both its
	// embedded fields match the envelope.
	macInput := make([]byte, 0, 1+len(body))
	macInput = append(macInput, domainConfirm)
	macInput = append(macInput, body...)
	expectedTag := hmacSHA256(g.key, macInput)
	if !hmac.Equal(tag, expectedTag) {
		return nil, ErrTokenAuth
	}

	n := binary.BigEndian.Uint64(body[:8])
	embeddedGroup := body[8 : 8+n]
	embeddedRID := binary.BigEndian.Uint64(body[8+n:])
	if !bytes.Equal(embeddedGroup, g.id) || embeddedRID != c.RotationID {
		return nil, ErrTokenAuth
	}

	rs, ok := iss.rotations[rotationMapKey(c.RotationID, g.id)]
	if !ok {
		return nil, fmt.Errorf("%w: id %d for group %q", ErrUnknownRotation, c.RotationID, c.GroupID)
	}
	return iss.applyLocked(rs), nil
}

// PrimaryPseudonym returns the pseudonym currently used for new logins of
// identity (tenant, subject) in a group.
func (iss *Issuer) PrimaryPseudonym(groupID, tenant, subject []byte) ([]byte, error) {
	iss.mu.RLock()
	defer iss.mu.RUnlock()

	g, ok := iss.groups[string(groupID)]
	if !ok {
		return nil, fmt.Errorf("%w: %q", ErrUnknownGroup, groupID)
	}
	return derivePseudonym(g.key, g.id, tenant, subject, g.primaryVersion), nil
}

// PseudonymAt returns the pseudonym an identity had in a group at the
// given version. Versions other than the primary one remain derivable so
// that migration old->new pairs can always be recomputed.
func (iss *Issuer) PseudonymAt(groupID, tenant, subject []byte, version uint64) ([]byte, error) {
	iss.mu.RLock()
	defer iss.mu.RUnlock()

	g, ok := iss.groups[string(groupID)]
	if !ok {
		return nil, fmt.Errorf("%w: %q", ErrUnknownGroup, groupID)
	}
	return derivePseudonym(g.key, g.id, tenant, subject, version), nil
}

// PrimaryVersion returns the current primary version of a group.
func (iss *Issuer) PrimaryVersion(groupID []byte) (uint64, error) {
	iss.mu.RLock()
	defer iss.mu.RUnlock()

	g, ok := iss.groups[string(groupID)]
	if !ok {
		return 0, fmt.Errorf("%w: %q", ErrUnknownGroup, groupID)
	}
	return g.primaryVersion, nil
}

// RotationPseudonym returns a pre-generated successor pseudonym captured
// by BeginRotation. It returns ErrUnknownIdentity if the identity was not
// registered when the rotation was pre-generated.
func (iss *Issuer) RotationPseudonym(groupID, tenant, subject []byte, rotationID uint64) ([]byte, error) {
	iss.mu.RLock()
	defer iss.mu.RUnlock()

	g, ok := iss.groups[string(groupID)]
	if !ok {
		return nil, fmt.Errorf("%w: %q", ErrUnknownGroup, groupID)
	}
	rs, ok := iss.rotations[rotationMapKey(rotationID, g.id)]
	if !ok {
		return nil, fmt.Errorf("%w: id %d for group %q", ErrUnknownRotation, rotationID, groupID)
	}
	p, ok := rs.candidates[identityKey(tenant, subject)]
	if !ok {
		return nil, fmt.Errorf("%w: rotation %d", ErrUnknownIdentity, rotationID)
	}
	return copyBytes(p), nil
}

// PendingRotations returns the rotation ids pre-generated for a group
// that have not been applied yet, in pre-generation order.
func (iss *Issuer) PendingRotations(groupID []byte) ([]uint64, error) {
	iss.mu.RLock()
	defer iss.mu.RUnlock()

	g, ok := iss.groups[string(groupID)]
	if !ok {
		return nil, fmt.Errorf("%w: %q", ErrUnknownGroup, groupID)
	}
	var out []uint64
	for _, rid := range g.rotationIDs {
		if !iss.rotations[rotationMapKey(rid, g.id)].applied {
			out = append(out, rid)
		}
	}
	return out, nil
}

// MigrationEntry is one old->new pseudonym correspondence inside a group.
type MigrationEntry struct {
	Tenant       []byte
	Subject      []byte
	FromVersion  uint64
	ToVersion    uint64
	RotationID   uint64
	OldPseudonym []byte
	NewPseudonym []byte
}

// MigrationList returns the migration list for one business system. The
// list contains only entries of the group that system belongs to: a
// system can never see another group's mappings.
//
// Entries are limited to rotations applied while the system was attached
// to the group. A system newly attached to a split-off group therefore
// receives none of the original group's historical mappings.
func (iss *Issuer) MigrationList(systemID []byte) ([]MigrationEntry, error) {
	iss.mu.RLock()
	defer iss.mu.RUnlock()

	gid, ok := iss.systems[string(systemID)]
	if !ok {
		return nil, fmt.Errorf("%w: %q", ErrUnknownSystem, systemID)
	}
	g := iss.groups[gid]

	// joinSeq is the first rotation id whose entries are visible. Zero
	// means the system was attached before any rotation existed.
	joinSeq := g.systemsJoin[string(systemID)]

	out := make([]MigrationEntry, 0, len(g.history))
	for _, e := range g.history {
		if e.RotationID >= joinSeq {
			out = append(out, MigrationEntry{
				Tenant:       copyBytes(e.Tenant),
				Subject:      copyBytes(e.Subject),
				FromVersion:  e.FromVersion,
				ToVersion:    e.ToVersion,
				RotationID:   e.RotationID,
				OldPseudonym: copyBytes(e.OldPseudonym),
				NewPseudonym: copyBytes(e.NewPseudonym),
			})
		}
	}
	return out, nil
}

// SplitGroup creates a new group out of an existing one and moves the
// named systems into it. The new group has its own fresh key and starts
// at version 0 with an empty history: moved systems lose visibility of
// the original group's historical mappings, and systems left behind keep
// theirs.
//
// Identities are shared into the new group (the same login is recognized
// across systems); its pseudonyms differ because the group id and key
// differ.
func (iss *Issuer) SplitGroup(oldGroupID, newGroupID, newKey []byte, systemIDs ...[]byte) error {
	if len(newGroupID) == 0 {
		return ErrEmptyGroupID
	}
	if len(newKey) < MinKeyLen {
		return ErrKeyTooShort
	}
	iss.mu.Lock()
	defer iss.mu.Unlock()

	oldG, ok := iss.groups[string(oldGroupID)]
	if !ok {
		return fmt.Errorf("%w: %q", ErrUnknownGroup, oldGroupID)
	}
	newGID := string(newGroupID)
	if _, ok := iss.groups[newGID]; ok {
		return ErrGroupExists
	}
	if len(systemIDs) == 0 {
		return errors.New("pseudorot: split must move at least one system")
	}
	for _, sid := range systemIDs {
		cur, ok := iss.systems[string(sid)]
		if !ok {
			return fmt.Errorf("%w: %q", ErrUnknownSystem, sid)
		}
		if cur != string(oldG.id) {
			return fmt.Errorf("pseudorot: system %q is not in the source group", sid)
		}
	}

	newG := &groupState{
		id:          copyBytes(newGroupID),
		key:         copyBytes(newKey),
		systems:     make(map[string]bool),
		systemsJoin: make(map[string]uint64),
	}
	iss.groups[newGID] = newG

	// The next rotation id after the split is the visibility boundary:
	// moved systems must see no mapping older than their join.
	boundary := iss.nextRotID
	for _, sid := range systemIDs {
		s := string(sid)
		delete(oldG.systems, s)
		newG.systems[s] = true
		newG.systemsJoin[s] = boundary
		iss.systems[s] = newGID
	}
	return nil
}
