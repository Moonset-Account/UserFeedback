package merklesigner

import (
	"bytes"
	"errors"
	"sync"
)

// Media model
//
// The signing state lives on two independent media that may lose power at
// different times:
//
//   - CounterStore is the "reserved leaf number" non-revertible counter.
//     A successful Add(1) reservation survives any later crash and can never
//     roll backwards.
//   - RecordStore is an ordinary, possibly stale record area holding sealed
//     receipts. It may be rewound to an older snapshot (rollback), so it can
//     lag behind the counter.
//
// All implementations are safe for concurrent use.

// ErrNoRecord reports that no record exists for a request ID.
var ErrNoRecord = errors.New("merklesigner: no record for request id")

// CounterStore is the durable non-revertible reservation counter.
type CounterStore interface {
	// Get returns the current counter value: the count of reserved leaves.
	// Valid reserved leaf numbers are 0..Get()-1.
	Get() (int, error)
	// Add reserves delta additional leaf numbers and returns the new value.
	// Implementations MUST guarantee that a completed Add is durable and
	// monotonic even if power is lost immediately afterwards.
	Add(delta int) (int, error)
}

// RecordStore is the ordinary durable area holding the sealed record set.
type RecordStore interface {
	// Load returns the stored record data. An unused store returns the
	// zero-value RecordData, not an error.
	Load() (RecordData, error)
	// Save atomically replaces the whole record data.
	Save(RecordData) error
}

// RecordData is the complete contents of the ordinary record area.
type RecordData struct {
	// Receipts are the sealed receipts, one per fully completed request.
	Receipts []Receipt
	// Skipped are leaf numbers reserved on the counter that will never carry
	// a receipt (crash before sealing, callback failure, ...). Sorted.
	Skipped []int
}

// Clone returns a deep copy so callers cannot mutate stored state by aliasing.
func (d RecordData) Clone() RecordData {
	out := RecordData{
		Receipts: make([]Receipt, len(d.Receipts)),
		Skipped:  append([]int(nil), d.Skipped...),
	}
	for i, r := range d.Receipts {
		out.Receipts[i] = r.clone()
	}
	return out
}

// MemCounter is an in-memory CounterStore with fault injection for tests.
type MemCounter struct {
	mu          sync.Mutex
	value       int
	failNextAdd bool
}

// NewMemCounter returns an empty in-memory counter.
func NewMemCounter() *MemCounter { return &MemCounter{} }

// Get implements CounterStore.
func (c *MemCounter) Get() (int, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.value, nil
}

// Add implements CounterStore.
func (c *MemCounter) Add(delta int) (int, error) {
	if delta <= 0 {
		return 0, errors.New("merklesigner: counter delta must be positive")
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.failNextAdd {
		c.failNextAdd = false
		return 0, errors.New("merklesigner: simulated counter media fault")
	}
	c.value += delta
	return c.value, nil
}

// FailNextAdd arms a one-shot failure for the next Add call, simulating loss
// of power before the reservation becomes durable.
func (c *MemCounter) FailNextAdd() {
	c.mu.Lock()
	c.failNextAdd = true
	c.mu.Unlock()
}

// Rewind simulates the counter medium being restored to an older image. The
// Signer treats this as a violation of the non-revertible contract.
func (c *MemCounter) Rewind(to int) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if to > c.value {
		return errors.New("merklesigner: rewind target must not be higher")
	}
	c.value = to
	return nil
}

// MemRecords is an in-memory RecordStore with snapshot/restore fault
// injection, modelling power loss and replacement by an older record area.
type MemRecords struct {
	mu       sync.Mutex
	data     RecordData
	snapshot *RecordData
	// FailNextSave arms a one-shot Save failure.
	FailNextSave bool
}

// NewMemRecords returns an empty in-memory record area.
func NewMemRecords() *MemRecords { return &MemRecords{} }

// Load implements RecordStore.
func (m *MemRecords) Load() (RecordData, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.data.Clone(), nil
}

// Save implements RecordStore.
func (m *MemRecords) Save(data RecordData) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.FailNextSave {
		m.FailNextSave = false
		return errors.New("merklesigner: simulated record media fault")
	}
	m.data = data.Clone()
	return nil
}

// Snapshot captures the current record area, e.g. right before a simulated
// crash window.
func (m *MemRecords) Snapshot() {
	m.mu.Lock()
	defer m.mu.Unlock()
	copied := m.data.Clone()
	m.snapshot = &copied
}

// Restore rewinds the record area to the captured snapshot. It models the
// "ordinary record area replaced by an older copy" recovery scenario.
func (m *MemRecords) Restore() error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.snapshot == nil {
		return errors.New("merklesigner: no record snapshot to restore")
	}
	m.data = m.snapshot.Clone()
	return nil
}

// Equal reports whether two record-data sets have identical contents.
func (d RecordData) Equal(other RecordData) bool {
	if len(d.Receipts) != len(other.Receipts) || len(d.Skipped) != len(other.Skipped) {
		return false
	}
	for i := range d.Skipped {
		if d.Skipped[i] != other.Skipped[i] {
			return false
		}
	}
	for i := range d.Receipts {
		if !d.Receipts[i].Equal(other.Receipts[i]) {
			return false
		}
	}
	return true
}

func equalBytes(a, b []byte) bool { return bytes.Equal(a, b) }
