package prefixbeam

import (
	"fmt"
	"sync"
)

// Batch is a collection of independent voice sessions processed by one
// inference batch. Sessions share a Config (symbol table and beam width) but
// keep fully independent decoder state. A session can be migrated out with
// Batch.Migrate and adopted by another Batch with Batch.Adopt; the returned
// session is then driven once by Session.ReplayLast before further
// Batch.Process calls.
//
// Batch serializes all registry and Batch-mediated session operations with a
// mutex. A Session itself is not safe for concurrent use: the migration
// replay and frame processing for one session must happen from one goroutine
// (the normal service model assigns a session to one batch worker).
type Batch struct {
	mu       sync.Mutex
	cfg      Config
	sessions map[string]*Session
}

// NewBatch creates an empty batch with the given kernel configuration.
// Invalid configurations are reported when a session is added or a handoff
// is adopted.
func NewBatch(cfg Config) *Batch {
	return &Batch{cfg: cfg, sessions: make(map[string]*Session)}
}

// ConfigsEqual reports whether two configurations define the same ordered
// vocabulary, blank id and beam width.
func ConfigsEqual(a, b Config) bool {
	if a.K != b.K || a.Table.BlankID != b.Table.BlankID {
		return false
	}
	if len(a.Table.Symbols) != len(b.Table.Symbols) {
		return false
	}
	for i := range a.Table.Symbols {
		if a.Table.Symbols[i] != b.Table.Symbols[i] {
			return false
		}
	}
	return true
}

// Config returns the batch configuration.
func (b *Batch) Config() Config {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.cfg
}

// Add creates and registers a new empty session with id. It errors if the id
// already exists or the configuration is invalid.
func (b *Batch) Add(id string) (*Session, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if id == "" {
		return nil, fmt.Errorf("prefixbeam: session id must not be empty")
	}
	if _, exists := b.sessions[id]; exists {
		return nil, fmt.Errorf("prefixbeam: session %q already exists in batch", id)
	}
	s, err := NewSessionWithID(id, b.cfg)
	if err != nil {
		return nil, err
	}
	b.sessions[id] = s
	return s, nil
}

// Has reports whether the batch contains a session with id.
func (b *Batch) Has(id string) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	_, ok := b.sessions[id]
	return ok
}

// Session returns the registered session. The caller must not use it without
// going through the Batch if other goroutines may call Batch methods.
func (b *Batch) Session(id string) (*Session, bool) {
	b.mu.Lock()
	defer b.mu.Unlock()
	s, ok := b.sessions[id]
	return s, ok
}

// Process feeds one frame to the named session. The batch lock is held for
// the duration of the kernel step so a concurrent Migrate cannot observe a
// half-advanced session.
func (b *Batch) Process(id string, f Frame) (FrameResult, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	s, ok := b.sessions[id]
	if !ok {
		return FrameResult{}, fmt.Errorf("prefixbeam: unknown session %q", id)
	}
	return s.ProcessFrame(f)
}

// Migrate removes session id from the batch and returns its Handoff for
// adoption by a new batch. The session must have at least one confirmed
// frame.
func (b *Batch) Migrate(id string) (Handoff, error) {
	b.mu.Lock()
	s, ok := b.sessions[id]
	if !ok {
		b.mu.Unlock()
		return Handoff{}, fmt.Errorf("prefixbeam: unknown session %q", id)
	}
	h, err := s.Handoff()
	if err != nil {
		b.mu.Unlock()
		return Handoff{}, err
	}
	delete(b.sessions, id)
	b.mu.Unlock()
	return h, nil
}

// Adopt restores a migrated handoff into this batch under h.SessionID and
// returns the session (with the last frame armed for ReplayLast). It errors
// if a session with the same id already exists.
func (b *Batch) Adopt(h Handoff) (*Session, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if h.SessionID == "" {
		return nil, fmt.Errorf("prefixbeam: handoff has empty SessionID")
	}
	if _, exists := b.sessions[h.SessionID]; exists {
		return nil, fmt.Errorf("prefixbeam: session %q already exists in batch", h.SessionID)
	}
	if !ConfigsEqual(h.Config, b.cfg) {
		// The kernel configuration (vocabulary/order/K) must match across the
		// migration; rational weights are only comparable under the same
		// label order and beam width semantics.
		return nil, fmt.Errorf("prefixbeam: handoff config does not match batch config")
	}
	s, err := RestoreHandoff(h)
	if err != nil {
		return nil, err
	}
	b.sessions[h.SessionID] = s
	return s, nil
}

// Len returns the number of sessions in the batch.
func (b *Batch) Len() int {
	b.mu.Lock()
	defer b.mu.Unlock()
	return len(b.sessions)
}
