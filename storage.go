package idxscan

import (
	"errors"
	"sort"
)

// ErrEOF is returned by Store.Read when the scan position is past the last
// index entry. It is a stable, inspectable condition rather than a failure.
var ErrEOF = errors.New("idxscan: end of index")

// Store is the only primitive surface the scan operator is allowed to use.
//
// It deliberately exposes just three data-moving operations:
//
//	Seek  - position the cursor at a boundary;
//	Read  - return the entry at the current position;
//	Next  - advance the position by one physical entry.
//
// There is no random access by row id, no count and no backwards movement.
// Position is an opaque, comparable handle that lets the operator assert a
// Seek strictly advanced the cursor; it exposes no data and cannot move it.
type Store interface {
	// Seek positions the cursor at the first entry whose key satisfies the
	// boundary (>= when Inclusive, > otherwise) in physical index order.
	Seek(b Boundary) error
	// Read returns the entry at the current position, or ErrEOF if the
	// cursor is positioned past the last entry.
	Read() (Entry, error)
	// Next moves the cursor to the next physical entry. Moving past the end
	// is legal; a subsequent Read returns ErrEOF.
	Next()
	// Position returns the opaque physical cursor handle. A later handle is
	// strictly greater than an earlier one; the handle past the last entry is
	// still valid and larger than every in-range handle.
	Position() Position
}

// Position is an opaque, monotonically increasing physical cursor handle.
type Position int64

// AccessOp identifies which primitive touched an index entry.
type AccessOp string

const (
	OpSeek AccessOp = "seek"
	OpRead AccessOp = "read"
	OpNext AccessOp = "next"
)

// AccessEvent records one physical index access. For Seek events RowID is the
// row id of the entry the seek landed on, or -1 when it landed past the end.
// For Read/Next events RowID identifies the touched entry (-1 when past end).
type AccessEvent struct {
	Op        AccessOp
	RowID     int64
	Inclusive bool
	// BoundaryKey is the full key given to a Seek; empty for other ops.
	BoundaryKey *Key
}

// MemStorage is an in-memory Store over a slice kept in physical index order.
// It records every primitive access so that gap-skipping behavior can be
// audited test-side.
type MemStorage struct {
	specs   SortSpecs
	entries []Entry
	pos     int

	mu     chan struct{} // token-based guard: acquire by receive, release by send
	reads  int
	events []AccessEvent
}

// NewMemStorage copies and physically sorts the supplied entries. Duplicate
// keys (same full composite key) are rejected because the index order must be
// a strict total order for the cursor logic to hold.
func NewMemStorage(specs SortSpecs, entries []Entry) (*MemStorage, error) {
	cp := make([]Entry, len(entries))
	copy(cp, entries)
	sort.SliceStable(cp, func(i, j int) bool {
		return compareKeys(cp[i].Key, cp[j].Key, specs) < 0
	})
	for i := 1; i < len(cp); i++ {
		if compareKeys(cp[i-1].Key, cp[i].Key, specs) == 0 {
			return nil, errors.New("idxscan: duplicate index key")
		}
	}
	mu := make(chan struct{}, 1)
	mu <- struct{}{}
	return &MemStorage{specs: specs, entries: cp, pos: 0, mu: mu}, nil
}

// Specs returns the physical ordering of the storage.
func (m *MemStorage) Specs() SortSpecs { return m.specs }

// Len reports how many entries the index holds.
func (m *MemStorage) Len() int { return len(m.entries) }

func (m *MemStorage) lock()   { <-m.mu }
func (m *MemStorage) unlock() { m.mu <- struct{}{} }

// Seek implements Store.
func (m *MemStorage) Seek(b Boundary) error {
	m.lock()
	defer m.unlock()

	idx := sort.Search(len(m.entries), func(i int) bool {
		c := compareKeys(m.entries[i].Key, b.Key, m.specs)
		if b.Inclusive {
			return c >= 0
		}
		return c > 0
	})
	m.pos = idx
	ev := AccessEvent{Op: OpSeek, Inclusive: b.Inclusive, BoundaryKey: &b.Key}
	if idx < len(m.entries) {
		ev.RowID = m.entries[idx].Key.RowID
	} else {
		ev.RowID = -1
	}
	m.events = append(m.events, ev)
	return nil
}

// Read implements Store.
func (m *MemStorage) Read() (Entry, error) {
	m.lock()
	defer m.unlock()

	if m.pos >= len(m.entries) {
		m.events = append(m.events, AccessEvent{Op: OpRead, RowID: -1})
		return Entry{}, ErrEOF
	}
	e := m.entries[m.pos]
	m.reads++
	m.events = append(m.events, AccessEvent{Op: OpRead, RowID: e.Key.RowID})
	return e, nil
}

// Next implements Store.
func (m *MemStorage) Next() {
	m.lock()
	defer m.unlock()

	m.pos++
	ev := AccessEvent{Op: OpNext}
	if m.pos < len(m.entries) {
		ev.RowID = m.entries[m.pos].Key.RowID
	} else {
		ev.RowID = -1
	}
	m.events = append(m.events, ev)
}

// Position implements Store.
func (m *MemStorage) Position() Position {
	m.lock()
	defer m.unlock()
	return Position(m.pos)
}

// ReadCount returns how many times Read returned a real (non-EOF) entry.
func (m *MemStorage) ReadCount() int {
	m.lock()
	defer m.unlock()
	return m.reads
}

// AccessLog returns a copy of the recorded primitive accesses.
func (m *MemStorage) AccessLog() []AccessEvent {
	m.lock()
	defer m.unlock()
	out := make([]AccessEvent, len(m.events))
	copy(out, m.events)
	return out
}

// ResetAccess clears the access counters and log without touching the data.
func (m *MemStorage) ResetAccess() {
	m.lock()
	defer m.unlock()
	m.reads = 0
	m.events = nil
}

// SnapshotEntries returns a copy of the physically ordered entries. It is a
// test/verification helper and is not part of the Store interface.
func (m *MemStorage) SnapshotEntries() []Entry {
	m.lock()
	defer m.unlock()
	out := make([]Entry, len(m.entries))
	copy(out, m.entries)
	return out
}
