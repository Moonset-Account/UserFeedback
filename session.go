package orproof

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"math/big"
	"sync"
	"time"
)

// Stateful login errors.
var (
	// ErrMissingSessionID is returned when a login attempt carries an empty
	// session number.
	ErrMissingSessionID = errors.New("orproof: empty session identifier")
	// ErrSessionExpired is returned when a challenge session is presented
	// after its deadline. No login state is written.
	ErrSessionExpired = errors.New("orproof: session has expired")
	// ErrSessionConflict is returned when a session id is replayed with a
	// different proof or a different registered key set, or when a new
	// challenge is issued for an already consumed session.
	ErrSessionConflict = errors.New("orproof: session already consumed by a different proof or key set")
)

// KeySet is the pair of registered public keys bound to one verifier. The
// group parameters are part of the binding so proofs from a different group
// can never be mistaken for proofs for this key set.
type KeySet struct {
	Params *Params
	Y1     *big.Int
	Y2     *big.Int
}

// NewKeySet validates the parameters and both registered public keys.
func NewKeySet(params *Params, y1, y2 *big.Int) (*KeySet, error) {
	if params == nil {
		return nil, ErrInvalidParams
	}
	if err := params.CheckElement(y1); err != nil {
		return nil, fmt.Errorf("registered key Y1: %w", err)
	}
	if err := params.CheckElement(y2); err != nil {
		return nil, fmt.Errorf("registered key Y2: %w", err)
	}
	return &KeySet{Params: params, Y1: new(big.Int).Set(y1), Y2: new(big.Int).Set(y2)}, nil
}

const keySetDomain = "orproof/keyset-v1\n"

// Fingerprint returns a stable hex identifier of the exact group parameters
// and ordered public-key pair. It is recorded alongside consumed sessions so
// replay across key sets is detectable at the state layer.
func (k *KeySet) Fingerprint() string {
	h := sha256.New()
	h.Write([]byte(keySetDomain))
	writeFingerprintField := func(v *big.Int) {
		raw := v.Bytes()
		if len(raw) == 0 {
			raw = []byte{0}
		}
		var prefix [4]byte
		// Lengths here are far below uint32.
		prefix[0] = byte(len(raw) >> 24)
		prefix[1] = byte(len(raw) >> 16)
		prefix[2] = byte(len(raw) >> 8)
		prefix[3] = byte(len(raw))
		h.Write(prefix[:])
		h.Write(raw)
	}
	writeFingerprintField(k.Params.P)
	writeFingerprintField(k.Params.Q)
	writeFingerprintField(k.Params.G)
	writeFingerprintField(k.Y1)
	writeFingerprintField(k.Y2)
	sum := h.Sum(nil)
	return hex.EncodeToString(sum)
}

// SessionPhase is the lifecycle phase of a session record.
type SessionPhase int

const (
	// PhasePending means a challenge session was issued and not yet consumed.
	PhasePending SessionPhase = iota
	// PhaseConsumed means a valid proof completed login and the record is
	// retained for idempotent replay.
	PhaseConsumed
)

// SessionRecord is the persisted/in-memory record of a session. The ledger is
// safe for concurrent use.
type SessionRecord struct {
	// ID is the length-prefixed session number used in the challenge.
	ID string
	// Phase is pending or consumed.
	Phase SessionPhase
	// KeySetFP is the fingerprint of the registered key set used at consume.
	KeySetFP string
	// ProofDigest is the canonical SHA-256 digest of the consumed proof.
	ProofDigest string
	// IssuedAt is when Issue created the pending session.
	IssuedAt time.Time
	// ExpiresAt is the challenge deadline. The zero value means no deadline.
	ExpiresAt time.Time
	// ConsumedAt is when login completed.
	ConsumedAt time.Time
}

// clone returns a value copy (all fields are value types).
func (r *SessionRecord) clone() *SessionRecord {
	if r == nil {
		return nil
	}
	cp := *r
	return &cp
}

// SessionLedger records issued challenge sessions and consumed sessions.
//
// Consume is the idempotent recording primitive: the first valid consumption
// moves a pending (or unknown) session to PhaseConsumed; a repeated Consume
// with the same key-set fingerprint and proof digest returns the stored
// record unchanged, while a different proof/key set is rejected.
type SessionLedger struct {
	mu      sync.Mutex
	clock   func() time.Time
	records map[string]*SessionRecord
}

// NewSessionLedger creates an empty ledger. If clock is nil time.Now is used;
// tests inject a fake clock to exercise expiry boundaries.
func NewSessionLedger(clock func() time.Time) *SessionLedger {
	if clock == nil {
		clock = time.Now
	}
	return &SessionLedger{clock: clock, records: make(map[string]*SessionRecord)}
}

// Issue registers a pending challenge session with a validity window of ttl.
// A non-positive ttl means the session has no deadline. Issuing the same id
// while a pending session is still valid returns the existing record
// (idempotent issuance); an expired pending session is reopened with a fresh
// deadline. Issuing an id that was already consumed returns ErrSessionConflict.
func (l *SessionLedger) Issue(id string, ttl time.Duration) (*SessionRecord, error) {
	if id == "" {
		return nil, ErrMissingSessionID
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	now := l.clock()
	if rec, ok := l.records[id]; ok {
		if rec.Phase == PhaseConsumed {
			return nil, fmt.Errorf("%w: session %q", ErrSessionConflict, id)
		}
		if !rec.ExpiresAt.IsZero() && !now.Before(rec.ExpiresAt) {
			rec.IssuedAt = now
			if ttl > 0 {
				rec.ExpiresAt = now.Add(ttl)
			} else {
				rec.ExpiresAt = time.Time{}
			}
		}
		return rec.clone(), nil
	}
	rec := &SessionRecord{ID: id, Phase: PhasePending, IssuedAt: now}
	if ttl > 0 {
		rec.ExpiresAt = now.Add(ttl)
	}
	l.records[id] = rec
	return rec.clone(), nil
}

// Consume records a verified login for id under keyFP/proofDigest.
//
// The caller must have already performed all field validation and
// cryptographic verification; Consume only handles the atomic state
// transition, expiry and idempotency.
func (l *SessionLedger) Consume(id, keyFP, proofDigest string) (*SessionRecord, error) {
	if id == "" {
		return nil, ErrMissingSessionID
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	now := l.clock()

	rec, ok := l.records[id]
	if !ok {
		// Stateless session id: record the consumed login directly.
		rec = &SessionRecord{
			ID:          id,
			Phase:       PhaseConsumed,
			KeySetFP:    keyFP,
			ProofDigest: proofDigest,
			ConsumedAt:  now,
		}
		l.records[id] = rec
		return rec.clone(), nil
	}

	switch rec.Phase {
	case PhaseConsumed:
		if rec.KeySetFP != keyFP || rec.ProofDigest != proofDigest {
			return nil, fmt.Errorf("%w: session %q", ErrSessionConflict, id)
		}
		// Idempotent retry of the exact same login request.
		return rec.clone(), nil
	case PhasePending:
		if !rec.ExpiresAt.IsZero() && !now.Before(rec.ExpiresAt) {
			return nil, fmt.Errorf("%w: session %q (deadline %s at now %s)",
				ErrSessionExpired, id, rec.ExpiresAt.Format(time.RFC3339Nano), now.Format(time.RFC3339Nano))
		}
		rec.Phase = PhaseConsumed
		rec.KeySetFP = keyFP
		rec.ProofDigest = proofDigest
		rec.ConsumedAt = now
		return rec.clone(), nil
	default:
		return nil, fmt.Errorf("%w: session %q in unknown phase", ErrSessionConflict, id)
	}
}

// Get returns a copy of the record for id.
func (l *SessionLedger) Get(id string) (*SessionRecord, bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	rec, ok := l.records[id]
	if !ok {
		return nil, false
	}
	return rec.clone(), true
}

// Len returns the number of session records (pending and consumed).
func (l *SessionLedger) Len() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return len(l.records)
}

// ConsumedCount returns the number of PhaseConsumed records.
func (l *SessionLedger) ConsumedCount() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	n := 0
	for _, rec := range l.records {
		if rec.Phase == PhaseConsumed {
			n++
		}
	}
	return n
}

// LoginState is the result of a successful idempotent login. It never contains
// the held branch index or any branch marker.
type LoginState struct {
	// SessionID is the session number bound into the challenge.
	SessionID string
	// KeySetFingerprint identifies the registered key set used.
	KeySetFingerprint string
	// ConsumedAt is the timestamp of the first successful consumption.
	ConsumedAt time.Time
	// ExpiresAt is the challenge-session deadline, if one was issued.
	ExpiresAt time.Time
	// ProofDigest identifies the exact proof accepted.
	ProofDigest string
}

// LoginOption configures a LoginService.
type LoginOption func(*LoginService)

// WithClock injects the time source used by the service and its default ledger.
func WithClock(clock func() time.Time) LoginOption {
	return func(s *LoginService) { s.clock = clock }
}

// WithLedger injects an existing SessionLedger (for example one shared with
// other components or driven by a fake clock).
func WithLedger(ledger *SessionLedger) LoginOption {
	return func(s *LoginService) { s.ledger = ledger }
}

// LoginService is the local identity verifier entry point: it binds one
// registered KeySet, verifies proofs and records consumed sessions
// idempotently.
type LoginService struct {
	ks     *KeySet
	ledger *SessionLedger
	clock  func() time.Time
}

// NewLoginService creates a verifier for ks. A ledger and time source may be
// injected via options; otherwise a fresh ledger backed by time.Now is used.
func NewLoginService(ks *KeySet, opts ...LoginOption) *LoginService {
	s := &LoginService{ks: ks, clock: time.Now}
	for _, opt := range opts {
		opt(s)
	}
	if s.ledger == nil {
		s.ledger = NewSessionLedger(s.clock)
	}
	return s
}

// KeySet returns the registered key set bound to this service.
func (s *LoginService) KeySet() *KeySet { return s.ks }

// Ledger exposes the underlying session ledger (for inspection/tests).
func (s *LoginService) Ledger() *SessionLedger { return s.ledger }

// IssueSession opens a challenge session with a deadline ttl. See
// SessionLedger.Issue for idempotency rules.
func (s *LoginService) IssueSession(id string, ttl time.Duration) (*SessionRecord, error) {
	return s.ledger.Issue(id, ttl)
}

// Login validates and verifies a proof for session id and, only on success,
// records the consumption.
//
// Order of operations (important for the "reject before writing login state"
// requirement):
//  1. non-empty session id and non-nil proof;
//  2. Proof.Validate: all fields present, scalars canonical, T elements are
//     legal subgroup members;
//  3. Verify: transcript challenge binding, challenge sum and both equations
//     against this service's registered keys;
//  4. ledger Consume: expiry check and atomic idempotent recording.
//
// Any failure before step 4 leaves the ledger untouched for that attempt.
// A retry carrying the exact same proof after a successful login returns the
// original LoginState (idempotent).
func (s *LoginService) Login(id string, proof *Proof) (*LoginState, error) {
	if id == "" {
		return nil, ErrMissingSessionID
	}
	if proof == nil {
		return nil, fmt.Errorf("%w: nil proof", ErrMissingField)
	}

	// Steps 1-3: all validation and cryptographic checks happen before any
	// state mutation.
	if err := proof.Validate(s.ks.Params); err != nil {
		return nil, err
	}
	if err := Verify(s.ks.Params, s.ks.Y1, s.ks.Y2, []byte(id), proof); err != nil {
		return nil, err
	}

	digest := proof.Digest()
	rec, err := s.ledger.Consume(id, s.ks.Fingerprint(), hex.EncodeToString(digest[:]))
	if err != nil {
		return nil, err
	}
	return &LoginState{
		SessionID:         rec.ID,
		KeySetFingerprint: rec.KeySetFP,
		ConsumedAt:        rec.ConsumedAt,
		ExpiresAt:         rec.ExpiresAt,
		ProofDigest:       rec.ProofDigest,
	}, nil
}
