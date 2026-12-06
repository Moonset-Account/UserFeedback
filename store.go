package encryptedindex

import (
	"context"
	"fmt"
	"sync"
	"time"
)

// HeadState is the committed chain head for one keyword. It is the durable
// linearization point for appends.
type HeadState struct {
	Keyword Keyword
	Seq     uint64
	Secret  LinkSecret
}

// IntentRecord is the durable idempotency record for a client request id.
type IntentRecord struct {
	RequestID   string
	Keyword     Keyword
	Fingerprint string
	TokenWire   string
	Head        HeadState
	CommittedAt time.Time
}

// MutationCommit is the atomic head+intent commit request. The encrypted record
// itself must already have been persisted via PutRecord before CommitMutation
// is called (write-ahead ordering).
type MutationCommit struct {
	// RequestID is the client-generated idempotency key.
	RequestID string
	// Fingerprint is the canonical mutation fingerprint used to detect
	// request-id reuse with conflicting payloads.
	Fingerprint string
	// TokenWire is the encoded capability returned to the client on success.
	TokenWire string
	// Expected is the head the client based this append on. A non-nil value
	// requires the stored head to match exactly; nil requires no head to exist.
	Expected *HeadState
	// NewHead is the head to install.
	NewHead HeadState
}

// Store is the durable storage layer required by the index.
//
// Implementations must make CommitMutation atomic with respect to the
// head update and intent insertion: a crash or concurrent caller can never
// observe a new head without its intent (or vice versa). PutRecord is the
// durability boundary for the encrypted record; a successful PutRecord means
// the blob survives a process restart.
type Store interface {
	// PutRecord persists the encrypted record blob at loc.
	PutRecord(ctx context.Context, loc [32]byte, blob []byte) error

	// GetRecord returns the blob stored at loc. Errors with ErrNotFound when
	// no record exists at that location.
	GetRecord(ctx context.Context, loc [32]byte) ([]byte, error)

	// GetHead returns the committed head for keyword. Errors with ErrNotFound
	// when the keyword has no committed chain yet.
	GetHead(ctx context.Context, keyword Keyword) (HeadState, error)

	// GetIntent returns the idempotency record for requestID. Errors with
	// ErrNotFound when the request has never committed.
	GetIntent(ctx context.Context, requestID string) (IntentRecord, error)

	// CommitMutation atomically records the idempotency intent and installs the
	// new head.
	//
	// If RequestID was already committed with the same fingerprint, the
	// existing intent is returned with duplicate=true and no state changes.
	// If it was committed with a different fingerprint, ErrRequestConflict is
	// returned. If the expected head does not match the current head,
	// ErrHeadConflict is returned and nothing is modified.
	CommitMutation(ctx context.Context, m MutationCommit) (intent IntentRecord, duplicate bool, err error)

	// ConsumeToken marks tokenID as presented for one-time use. It returns
	// consumed=true on the first presentation and consumed=false when the
	// token was already consumed.
	ConsumeToken(ctx context.Context, tokenID [tokenIDSize]byte) (consumed bool, err error)
}

// MemoryStore is an in-process Store backed by maps.
//
// It models a durable local disk for the synthetic validation: every successful
// write is immediately visible to a new Client/Index built over the same
// MemoryStore (i.e. a simulated process restart), while all coordinating state
// lives inside the store rather than in client memory. It is safe for
// concurrent use. It is not a production durable store; the interface is the
// integration point for a real KV backend.
type MemoryStore struct {
	mu      sync.RWMutex
	records map[[32]byte][]byte
	heads   map[Keyword]HeadState
	intents map[string]IntentRecord
	tokens  map[[tokenIDSize]byte]struct{}
}

// NewMemoryStore creates an empty MemoryStore.
func NewMemoryStore() *MemoryStore {
	return &MemoryStore{
		records: map[[32]byte][]byte{},
		heads:   map[Keyword]HeadState{},
		intents: map[string]IntentRecord{},
		tokens:  map[[tokenIDSize]byte]struct{}{},
	}
}

// PutRecord implements Store.
func (s *MemoryStore) PutRecord(_ context.Context, loc [32]byte, blob []byte) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	// Store a copy so later caller mutations cannot alias stored bytes.
	stored := make([]byte, len(blob))
	copy(stored, blob)
	s.records[loc] = stored
	return nil
}

// GetRecord implements Store.
func (s *MemoryStore) GetRecord(_ context.Context, loc [32]byte) ([]byte, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	blob, ok := s.records[loc]
	if !ok {
		return nil, fmt.Errorf("%w: record at loc %x", ErrNotFound, loc[:8])
	}
	out := make([]byte, len(blob))
	copy(out, blob)
	return out, nil
}

// GetHead implements Store.
func (s *MemoryStore) GetHead(_ context.Context, keyword Keyword) (HeadState, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	h, ok := s.heads[keyword]
	if !ok {
		return HeadState{}, fmt.Errorf("%w: head for keyword %q", ErrNotFound, keyword)
	}
	return h, nil
}

// GetIntent implements Store.
func (s *MemoryStore) GetIntent(_ context.Context, requestID string) (IntentRecord, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	ir, ok := s.intents[requestID]
	if !ok {
		return IntentRecord{}, fmt.Errorf("%w: intent %q", ErrNotFound, requestID)
	}
	return ir, nil
}

// CommitMutation implements Store.
func (s *MemoryStore) CommitMutation(_ context.Context, m MutationCommit) (IntentRecord, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	if existing, ok := s.intents[m.RequestID]; ok {
		if existing.Fingerprint != m.Fingerprint {
			return IntentRecord{}, false, fmt.Errorf("%w: request id %q", ErrRequestConflict, m.RequestID)
		}
		return existing, true, nil
	}

	current, headExists := s.heads[m.NewHead.Keyword]
	if m.Expected == nil {
		if headExists {
			return IntentRecord{}, false, fmt.Errorf("%w: expected no head for %q but seq=%d exists",
				ErrHeadConflict, m.NewHead.Keyword, current.Seq)
		}
	} else {
		if !headExists {
			return IntentRecord{}, false, fmt.Errorf("%w: expected head seq=%d for %q but none exists",
				ErrHeadConflict, m.Expected.Seq, m.NewHead.Keyword)
		}
		if current.Seq != m.Expected.Seq || current.Secret != m.Expected.Secret {
			return IntentRecord{}, false, fmt.Errorf("%w: expected seq=%d secret=%x, actual seq=%d secret=%x",
				ErrHeadConflict, m.Expected.Seq, m.Expected.Secret[:8], current.Seq, current.Secret[:8])
		}
	}

	s.heads[m.NewHead.Keyword] = m.NewHead
	ir := IntentRecord{
		RequestID:   m.RequestID,
		Keyword:     m.NewHead.Keyword,
		Fingerprint: m.Fingerprint,
		TokenWire:   m.TokenWire,
		Head:        m.NewHead,
		CommittedAt: time.Now().UTC(),
	}
	s.intents[m.RequestID] = ir
	return ir, false, nil
}

// ConsumeToken implements Store.
func (s *MemoryStore) ConsumeToken(_ context.Context, tokenID [tokenIDSize]byte) (bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, used := s.tokens[tokenID]; used {
		return false, nil
	}
	s.tokens[tokenID] = struct{}{}
	return true, nil
}

// ---- Test/inspection helpers (safe for in-package tests) ----

// RecordCount returns the number of persisted encrypted records.
func (s *MemoryStore) RecordCount() int {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return len(s.records)
}

// HasRecord reports whether a record exists at loc.
func (s *MemoryStore) HasRecord(loc [32]byte) bool {
	s.mu.RLock()
	defer s.mu.RUnlock()
	_, ok := s.records[loc]
	return ok
}

// RecordLocations returns all stored record locations in map iteration order.
func (s *MemoryStore) RecordLocations() [][32]byte {
	s.mu.RLock()
	defer s.mu.RUnlock()
	locs := make([][32]byte, 0, len(s.records))
	for loc := range s.records {
		locs = append(locs, loc)
	}
	return locs
}

// deleteRecordForTest removes a record; used by fault-injection tests.
func (s *MemoryStore) deleteRecordForTest(loc [32]byte) {
	s.mu.Lock()
	defer s.mu.Unlock()
	delete(s.records, loc)
}

// tamperRecordForTest flips one ciphertext byte at offset within the stored
// blob (default: inside the ciphertext region). Used by auth-failure tests.
func (s *MemoryStore) tamperRecordForTest(loc [32]byte, offset int) {
	s.mu.Lock()
	defer s.mu.Unlock()
	blob, ok := s.records[loc]
	if !ok {
		return
	}
	if offset < 0 || offset >= len(blob) {
		offset = len(blob) - 1
	}
	blob[offset] ^= 0xFF
}
