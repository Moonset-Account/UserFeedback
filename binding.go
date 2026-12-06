// Package channelbinding implements the local protocol model for binding an
// upper-layer login to the bidirectional secure channel it actually traversed.
//
// The model records, at both endpoints:
//
//   - the endpoint role (initiator / responder);
//   - both parties' random quantities (nonces);
//   - the confirmed protocol selection;
//   - logical extensions acknowledged sequentially by both parties;
//   - the channel generation (epoch).
//
// The record is serialized with a typed, length-prefixed canonical encoding
// (see codec.go) and digested with SHA-256 to produce the binding value.
// The canonical preimage is role-symmetric: parties are ordered by role, so
// transcripts replayed from either direction recompute the same digest.
//
// The package is offline and dependency-free (Go standard library only).
package channelbinding

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"fmt"
	"sort"
)

// Role is the canonical role of one endpoint in the channel.
type Role uint8

const (
	// RoleInitiator is the endpoint that starts the binding handshake.
	RoleInitiator Role = 1
	// RoleResponder is the endpoint that answers the initiator.
	RoleResponder Role = 2
)

// Valid reports whether r is a known protocol role.
func (r Role) Valid() bool {
	return r == RoleInitiator || r == RoleResponder
}

// String returns the stable textual name of the role.
func (r Role) String() string {
	switch r {
	case RoleInitiator:
		return "initiator"
	case RoleResponder:
		return "responder"
	default:
		return fmt.Sprintf("role(%d)", uint8(r))
	}
}

// Party is one endpoint's contribution to the binding context: its role and
// its random quantity.
type Party struct {
	Role  Role
	Nonce []byte
}

// Choice is one confirmed protocol selection entry (key/value). Selections are
// a canonical set: encoding sorts entries by key, so confirmation insertion
// order cannot change the binding value.
type Choice struct {
	Key   string
	Value string
}

// Selection is the confirmed protocol selection for a generation.
type Selection struct {
	Choices []Choice
}

// Extension is one logical protocol extension. Its Data is the fully
// reassembled extension payload; transport fragmentation is handled by
// AssembleFragments. The slice order of Context.Extensions is the joint
// sequential acknowledgment order and is part of the binding.
type Extension struct {
	ID      string
	Version uint16
	Data    []byte
}

// Context is the complete, canonical binding record for one channel generation.
type Context struct {
	// Generation is the monotonic channel epoch. Generations start at 1 and
	// advance on every jointly confirmed renegotiation.
	Generation uint64

	// Parties contains exactly the initiator and responder parties. The
	// canonical encoding sorts them by role, so callers may supply them in
	// either order.
	Parties []Party

	// Selection is the confirmed protocol choice set.
	Selection Selection

	// Extensions are the mutually acknowledged logical extensions in joint
	// acknowledgment order, with duplicate logical IDs collapsed.
	Extensions []Extension
}

// NewNonce returns a cryptographically random nonce of the requested length.
// It is a helper for synthesizing realistic local inputs; deterministic tests
// use fixed byte patterns instead.
func NewNonce(length int) ([]byte, error) {
	if length <= 0 {
		return nil, fmt.Errorf("channelbinding: nonce length must be positive, got %d", length)
	}
	n := make([]byte, length)
	if _, err := rand.Read(n); err != nil {
		return nil, fmt.Errorf("channelbinding: read random nonce: %w", err)
	}
	return n, nil
}

// NewContext validates and normalizes a binding context.
//
// Normalization performs the canonicalization that makes both endpoints agree:
// party slices are validated as the two known roles (encoding sorts them),
// selection choices are sorted by key with duplicate keys rejected, and
// extensions are collapsed by logical ID: repeated identical extensions count
// once, while the same ID with different version/payload is rejected.
// Extension order is preserved as the sequential acknowledgment order.
// All byte slices are copied so the returned context owns its data.
func NewContext(generation uint64, parties []Party, selection Selection, extensions []Extension) (*Context, error) {
	if generation == 0 {
		return nil, fmt.Errorf("%w: generation must be >= 1", ErrInvalidContext)
	}
	if len(parties) != 2 {
		return nil, fmt.Errorf("%w: expected exactly 2 parties, got %d", ErrInvalidContext, len(parties))
	}

	c := &Context{Generation: generation}
	seenRoles := make(map[Role]bool, 2)
	for _, p := range parties {
		if !p.Role.Valid() {
			return nil, fmt.Errorf("%w: %w", ErrInvalidContext, ErrInvalidRole)
		}
		if seenRoles[p.Role] {
			return nil, fmt.Errorf("%w: duplicate party role %s", ErrInvalidContext, p.Role)
		}
		seenRoles[p.Role] = true
		if len(p.Nonce) == 0 {
			return nil, fmt.Errorf("%w: nonce for %s is empty", ErrEmptyNonce, p.Role)
		}
		c.Parties = append(c.Parties, Party{Role: p.Role, Nonce: cloneBytes(p.Nonce)})
	}

	choices := make([]Choice, len(selection.Choices))
	copy(choices, selection.Choices)
	seenKeys := make(map[string]bool, len(choices))
	for _, ch := range choices {
		if ch.Key == "" {
			return nil, fmt.Errorf("%w: choice key must not be empty", ErrInvalidContext)
		}
		if seenKeys[ch.Key] {
			return nil, fmt.Errorf("%w: %q", ErrDuplicateChoice, ch.Key)
		}
		seenKeys[ch.Key] = true
	}
	sort.Slice(choices, func(i, j int) bool { return choices[i].Key < choices[j].Key })
	c.Selection.Choices = choices

	idIndex := make(map[string]int, len(extensions))
	for _, ex := range extensions {
		if ex.ID == "" {
			return nil, fmt.Errorf("%w: extension id must not be empty", ErrInvalidContext)
		}
		if idx, ok := idIndex[ex.ID]; ok {
			prev := c.Extensions[idx]
			if prev.Version != ex.Version || !bytes.Equal(prev.Data, ex.Data) {
				return nil, fmt.Errorf("%w: %q", ErrConflictingExtension, ex.ID)
			}
			// Identical repeat of the same logical extension: count once.
			continue
		}
		idIndex[ex.ID] = len(c.Extensions)
		c.Extensions = append(c.Extensions, Extension{
			ID:      ex.ID,
			Version: ex.Version,
			Data:    cloneBytes(ex.Data),
		})
	}
	return c, nil
}

// NewEndpointContext builds the role-symmetric canonical context from one
// endpoint's local viewpoint: selfRole's nonce is selfNonce and the other
// party's nonce is peerNonce. Either endpoint calling this with its own role
// and the same pair of nonces yields an equal context and therefore the same
// binding digest.
func NewEndpointContext(generation uint64, selfRole Role, selfNonce, peerNonce []byte, selection Selection, extensions []Extension) (*Context, error) {
	if !selfRole.Valid() {
		return nil, fmt.Errorf("%w: %w", ErrInvalidContext, ErrInvalidRole)
	}
	var parties []Party
	if selfRole == RoleInitiator {
		parties = []Party{
			{Role: RoleInitiator, Nonce: selfNonce},
			{Role: RoleResponder, Nonce: peerNonce},
		}
	} else {
		parties = []Party{
			{Role: RoleInitiator, Nonce: peerNonce},
			{Role: RoleResponder, Nonce: selfNonce},
		}
	}
	return NewContext(generation, parties, selection, extensions)
}

// Clone returns a deep copy of the context.
func (c *Context) Clone() *Context {
	if c == nil {
		return nil
	}
	cp := &Context{Generation: c.Generation}
	cp.Parties = make([]Party, len(c.Parties))
	for i, p := range c.Parties {
		cp.Parties[i] = Party{Role: p.Role, Nonce: cloneBytes(p.Nonce)}
	}
	cp.Selection.Choices = make([]Choice, len(c.Selection.Choices))
	copy(cp.Selection.Choices, c.Selection.Choices)
	cp.Extensions = make([]Extension, len(c.Extensions))
	for i, e := range c.Extensions {
		cp.Extensions[i] = Extension{ID: e.ID, Version: e.Version, Data: cloneBytes(e.Data)}
	}
	return cp
}

// validate checks the structural invariants of a context without normalizing
// it. It is used by the channel before accepting a caller-supplied candidate.
func (c *Context) validate() error {
	if c == nil {
		return fmt.Errorf("%w: nil context", ErrInvalidContext)
	}
	if c.Generation == 0 {
		return fmt.Errorf("%w: generation must be >= 1", ErrInvalidContext)
	}
	if len(c.Parties) != 2 {
		return fmt.Errorf("%w: expected exactly 2 parties, got %d", ErrInvalidContext, len(c.Parties))
	}
	roles := map[Role]bool{}
	for _, p := range c.Parties {
		if !p.Role.Valid() {
			return fmt.Errorf("%w: %w", ErrInvalidContext, ErrInvalidRole)
		}
		if roles[p.Role] {
			return fmt.Errorf("%w: duplicate party role %s", ErrInvalidContext, p.Role)
		}
		roles[p.Role] = true
		if len(p.Nonce) == 0 {
			return fmt.Errorf("%w: nonce for %s is empty", ErrEmptyNonce, p.Role)
		}
	}
	keys := map[string]bool{}
	for _, ch := range c.Selection.Choices {
		if ch.Key == "" {
			return fmt.Errorf("%w: choice key must not be empty", ErrInvalidContext)
		}
		if keys[ch.Key] {
			return fmt.Errorf("%w: %q", ErrDuplicateChoice, ch.Key)
		}
		keys[ch.Key] = true
	}
	ids := map[string]bool{}
	for _, ex := range c.Extensions {
		if ex.ID == "" {
			return fmt.Errorf("%w: extension id must not be empty", ErrInvalidContext)
		}
		if ids[ex.ID] {
			return fmt.Errorf("%w: repeated extension id %q (use NewContext normalization or AssembleFragments)", ErrConflictingExtension, ex.ID)
		}
		ids[ex.ID] = true
	}
	return nil
}

// CanonicalBytes serializes the context into the deterministic typed and
// length-prefixed byte preimage that is digested for the binding value.
func (c *Context) CanonicalBytes() ([]byte, error) {
	if err := c.validate(); err != nil {
		return nil, err
	}

	w := &tlvBuf{}
	w.text(tagDomain, DomainSeparator)
	w.u64(tagGeneration, c.Generation)

	// Party order is canonical by role, making the encoding independent of
	// which endpoint is producing the record.
	parties := make([]Party, len(c.Parties))
	copy(parties, c.Parties)
	sort.Slice(parties, func(i, j int) bool { return parties[i].Role < parties[j].Role })
	for _, p := range parties {
		pw := &tlvBuf{}
		pw.u8(tagRole, byte(p.Role))
		pw.raw(tagNonce, p.Nonce)
		w.appendTLV(tagParty, pw.b)
	}

	// Choice set: sorted by key for a canonical encoding.
	choices := make([]Choice, len(c.Selection.Choices))
	copy(choices, c.Selection.Choices)
	sort.Slice(choices, func(i, j int) bool { return choices[i].Key < choices[j].Key })
	sw := &tlvBuf{}
	for _, ch := range choices {
		cw := &tlvBuf{}
		cw.text(tagKey, ch.Key)
		cw.text(tagValue, ch.Value)
		sw.appendTLV(tagChoice, cw.b)
	}
	w.appendTLV(tagSelection, sw.b)

	// Extensions: preserve joint acknowledgment order; the explicit ordinal
	// makes the ordering part of the typed record.
	ew := &tlvBuf{}
	for i, ex := range c.Extensions {
		xw := &tlvBuf{}
		xw.text(tagExtID, ex.ID)
		xw.u64(tagExtVersion, uint64(ex.Version))
		xw.u64(tagExtOrder, uint64(i+1))
		xw.raw(tagExtData, ex.Data)
		ew.appendTLV(tagExtension, xw.b)
	}
	w.appendTLV(tagExtensions, ew.b)

	return w.b, nil
}

// Digest is a SHA-256 binding value.
type Digest [sha256.Size]byte

// Hex returns the lowercase hexadecimal representation.
func (d Digest) Hex() string { return hex.EncodeToString(d[:]) }

// String implements fmt.Stringer.
func (d Digest) String() string { return d.Hex() }

// Bytes returns a copy of the digest bytes.
func (d Digest) Bytes() []byte { return cloneBytes(d[:]) }

// Bind computes the binding digest of a context.
func Bind(c *Context) (Digest, error) {
	preimage, err := c.CanonicalBytes()
	if err != nil {
		return Digest{}, err
	}
	return sha256.Sum256(preimage), nil
}

// Verify recomputes the context binding and compares it with want in constant
// time. It returns false (and no error) when the digest does not match.
func Verify(c *Context, want Digest) (bool, error) {
	got, err := Bind(c)
	if err != nil {
		return false, err
	}
	return subtle.ConstantTimeCompare(got[:], want[:]) == 1, nil
}

// VerifyHex decodes a hexadecimal binding value and verifies it.
func VerifyHex(c *Context, wantHex string) (bool, error) {
	raw, err := hex.DecodeString(wantHex)
	if err != nil {
		return false, fmt.Errorf("channelbinding: invalid binding hex: %w", err)
	}
	if len(raw) != sha256.Size {
		return false, fmt.Errorf("channelbinding: binding hex must encode %d bytes, got %d", sha256.Size, len(raw))
	}
	var want Digest
	copy(want[:], raw)
	return Verify(c, want)
}

// Equal reports whether two contexts have identical canonical encodings.
func (c *Context) Equal(other *Context) bool {
	if c == nil || other == nil {
		return c == other
	}
	b1, err1 := c.CanonicalBytes()
	b2, err2 := other.CanonicalBytes()
	if err1 != nil || err2 != nil {
		return false
	}
	return bytes.Equal(b1, b2)
}

// FirstByteDifference returns the first offset at which a and b differ. If the
// prefixes are equal but lengths differ, the offset is the common length. The
// second return value is true when the byte slices are identical.
func FirstByteDifference(a, b []byte) (offset int, equal bool) {
	n := len(a)
	if len(b) < n {
		n = len(b)
	}
	for i := 0; i < n; i++ {
		if a[i] != b[i] {
			return i, false
		}
	}
	if len(a) == len(b) {
		return n, true
	}
	return n, false
}

func cloneBytes(b []byte) []byte {
	if b == nil {
		return nil
	}
	out := make([]byte, len(b))
	copy(out, b)
	return out
}
