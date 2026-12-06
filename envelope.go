// Package envelope implements an envelope-encryption master-key rotation
// state machine for a block store.
//
// A data block is encrypted with a data key. That data key is itself wrapped
// (enveloped) under a master key, producing one or more envelopes. Block
// snapshots reference the wrapped envelopes they were created with, so a data
// ciphertext never has to change while the master key that protects it is
// rotated.
//
// The Migrator in this package performs, per block:
//
//  1. trial-unwraps the existing envelope set to recover the data key,
//  2. wraps the data key under the new master key (a new envelope),
//  3. independently re-reads the persisted record and unwraps the new
//     envelope to confirm it yields the same data key,
//  4. only then removes the old envelopes from the block's active read path.
//
// Each phase is persisted before the next begins, so a process may restart
// after any persisted step and continue where it left off.
//
// The master-key operations are injected through the KeyModule interface so
// the state machine can be exercised with deterministic synthetic keys in
// tests. The ciphertext digest recorded for a block is never modified; the
// engine only carries it across steps and lets callers verify it.
package envelope

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"sync"
)

// BlockID identifies a data block whose data key is enveloped.
type BlockID string

// DataKeyID identifies the data key that encrypts a block.
type DataKeyID string

// MasterKeyID identifies a master key that wraps data keys.
type MasterKeyID string

// EnvelopeID uniquely identifies one wrapped copy of a data key.
type EnvelopeID string

// Digest is the SHA-256 digest of a block's ciphertext. It is fixed at
// migration start and must remain unchanged for the whole migration.
type Digest [32]byte

// DigestOf returns the SHA-256 digest of the supplied ciphertext bytes.
func DigestOf(ciphertext []byte) Digest {
	return Digest(sha256.Sum256(ciphertext))
}

// Envelope is one wrapped copy of a data key. Wrapped holds the opaque
// wrapped material; the state machine never inspects or rewrites it.
type Envelope struct {
	ID          EnvelopeID
	MasterKeyID MasterKeyID
	DataKeyID   DataKeyID
	Wrapped     []byte
}

// clone returns a deep copy so callers crossing the persistence boundary
// cannot mutate engine-owned slices.
func (e Envelope) clone() Envelope {
	return Envelope{
		ID:          e.ID,
		MasterKeyID: e.MasterKeyID,
		DataKeyID:   e.DataKeyID,
		Wrapped:     append([]byte(nil), e.Wrapped...),
	}
}

// KeyModule is the injectable master-key boundary. A real deployment would
// back this with a hardware key store or KMS; tests inject a deterministic
// stand-in.
type KeyModule interface {
	// Wrap wraps the plaintext data key under master and returns a fresh
	// envelope carrying a new ID.
	Wrap(master MasterKeyID, dataKey DataKeyID, key []byte) (Envelope, error)
	// TryUnwrap attempts to recover the plaintext data key from env. It
	// returns an error when the envelope is corrupted or the master key is
	// unavailable.
	TryUnwrap(env Envelope) ([]byte, error)
}

// Errors returned by the state machine.
var (
	// ErrBlockUnreadable means no envelope on the block can be unwrapped,
	// so the data key cannot be recovered and migration cannot proceed.
	ErrBlockUnreadable = errors.New("envelope: block unreadable: no working envelope")
	// ErrDigestMismatch means a caller presented a ciphertext digest that
	// differs from the one fixed at migration start.
	ErrDigestMismatch = errors.New("envelope: ciphertext digest mismatch")
	// ErrInputConflict means Begin was called with an input that disagrees
	// with an already-persisted migration record for the same block.
	ErrInputConflict = errors.New("envelope: input conflicts with existing migration record")
	// ErrVerification means the independently re-read new envelope did not
	// unwrap to the original data key; old envelopes are not removed.
	ErrVerification = errors.New("envelope: independent verification of new envelope failed")
	// ErrKeyInconsistent means two working old envelopes unwrap to
	// different data keys, so the block state is contradictory.
	ErrKeyInconsistent = errors.New("envelope: working envelopes disagree on data key")
	// ErrUnknownBlock means no migration record exists for the block.
	ErrUnknownBlock = errors.New("envelope: unknown block")
	// ErrInvalidInput means the migration input failed validation.
	ErrInvalidInput = errors.New("envelope: invalid migration input")
	// ErrSnapshotNotFound means the snapshot ID is not registered.
	ErrSnapshotNotFound = errors.New("envelope: snapshot not found")
)

// ErrCorruptedEnvelope is the sentinel a KeyModule implementation may wrap
// when a specific envelope cannot be unwrapped. The state machine treats any
// TryUnwrap error as "this envelope is not a working path".
var ErrCorruptedEnvelope = errors.New("envelope: corrupted envelope")

// EnvelopeRef is an auditable, non-secret reference to one envelope.
type EnvelopeRef struct {
	BlockID     BlockID
	EnvelopeID  EnvelopeID
	MasterKeyID MasterKeyID
	DataKeyID   DataKeyID
}

func (e Envelope) ref(block BlockID) EnvelopeRef {
	return EnvelopeRef{
		BlockID:     block,
		EnvelopeID:  e.ID,
		MasterKeyID: e.MasterKeyID,
		DataKeyID:   e.DataKeyID,
	}
}

func (r EnvelopeRef) String() string {
	return fmt.Sprintf("%s[%s/%s]", r.EnvelopeID, r.MasterKeyID, r.DataKeyID)
}

// Store persists migration records. Implementations must return deep copies
// from Load and copy on Save so the migrator can rely on the stored record as
// an independent read path.
type Store interface {
	Load(block BlockID) (Record, bool, error)
	Save(record Record) error
	List() ([]Record, error)
}

// MemoryStore is a concurrency-safe in-memory Store used for tests and
// single-process demonstrations.
type MemoryStore struct {
	mu      sync.RWMutex
	records map[BlockID]Record
}

// NewMemoryStore returns an empty in-memory store.
func NewMemoryStore() *MemoryStore {
	return &MemoryStore{records: make(map[BlockID]Record)}
}

// Load implements Store.
func (s *MemoryStore) Load(block BlockID) (Record, bool, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	rec, ok := s.records[block]
	if !ok {
		return Record{}, false, nil
	}
	return rec.clone(), true, nil
}

// Save implements Store.
func (s *MemoryStore) Save(record Record) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.records[record.BlockID] = record.clone()
	return nil
}

// List implements Store.
func (s *MemoryStore) List() ([]Record, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	out := make([]Record, 0, len(s.records))
	for _, rec := range s.records {
		out = append(out, rec.clone())
	}
	return out, nil
}
