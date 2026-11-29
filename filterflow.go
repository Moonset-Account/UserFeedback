// Package filterflow is an embeddable, partition-based message dispatcher with
// versioned subscription filters.
//
// Partitions expose a monotonically increasing Position. A filter Version is
// installed for a partition by declaring a cutover point: positions strictly
// below the cutover are evaluated with the previous version, positions at or
// above it with the new one. Because the version is chosen per position,
// messages that were read but never acknowledged before a cutover are
// re-delivered with the filter they were originally evaluated against, while
// everything at or after the cutover uses the new filter.
//
// A message that does not match its filter is "skipped". Skips are evaluated
// by the dispatcher, so they advance the contiguous acknowledgement boundary
// even though the consumer never sees them: the boundary is the highest
// position such that every earlier position is either acknowledged or filtered
// out, capped by what has actually been delivered.
//
// A filter version can only be released once every partition that installs it
// has durably acknowledged past the last position it covers. Acknowledgement
// receipts are tagged with a subscription generation and a partition owner
// epoch; they are only accepted while those match the partition's current
// values, so a reconnecting subscriber or a pre-migration owner can never move
// the durable boundary with stale receipts.
package filterflow

import (
	"errors"
	"sync"
)

// PartitionID identifies a partition with its own monotonic position space.
type PartitionID string

// Position is a zero-based, monotonically increasing offset within a partition.
// NoPosition denotes "before the first message", i.e. an empty prefix.
type Position int64

// NoPosition is the position before the first message of a partition.
const NoPosition Position = -1

// Version identifies one generation of a subscription filter predicate.
type Version uint64

// Predicate reports whether a payload passes a filter version.
type Predicate func(payload string) bool

// Message is one entry in a partition's log.
type Message struct {
	Position Position
	Payload  string
}

var (
	ErrUnknownPartition   = errors.New("filterflow: unknown partition")
	ErrPartitionExists    = errors.New("filterflow: partition already exists")
	ErrVersionExists      = errors.New("filterflow: filter version already registered")
	ErrNilPredicate       = errors.New("filterflow: nil predicate")
	ErrVersionOrder       = errors.New("filterflow: cutover version must increase")
	ErrCutoverConflict    = errors.New("filterflow: cutover must lie strictly after the durable boundary")
	ErrInvalidCutover     = errors.New("filterflow: cutover position must not be negative")
	ErrStaleGeneration    = errors.New("filterflow: stale subscription generation")
	ErrStaleEpoch         = errors.New("filterflow: stale partition owner epoch")
	ErrMigrating          = errors.New("filterflow: partition is migrating")
	ErrNotMigrating       = errors.New("filterflow: partition is not migrating")
	ErrAckBeyondDelivered = errors.New("filterflow: acknowledgement beyond delivered offset")
	ErrInvalidAck         = errors.New("filterflow: acknowledgement position out of range")
	ErrSessionClosed      = errors.New("filterflow: session is closed")
	ErrInvalidBatch       = errors.New("filterflow: batch size must be positive")
	ErrNotReleasable      = errors.New("filterflow: filter version is not releasable")
	ErrReleaseUnknown     = errors.New("filterflow: filter version is not installed in any partition")
)

// ReceiptKind distinguishes delivery-progress receipts from acknowledgements.
type ReceiptKind int

const (
	// ReceiptRead records that positions up to Through were delivered and
	// evaluated, and therefore that non-matching ones were skipped.
	ReceiptRead ReceiptKind = iota
	// ReceiptAck records a consumer acknowledgement through Through.
	ReceiptAck
)

func (k ReceiptKind) String() string {
	switch k {
	case ReceiptRead:
		return "read"
	case ReceiptAck:
		return "ack"
	default:
		return "unknown"
	}
}

// Receipt is one durable progress observation for a partition. Through is an
// inclusive offset. Generation and Epoch record the subscription generation and
// owner epoch under which the receipt was written; the merge only trusts
// receipts whose values match the partition's current owner. When ownership
// changes, the dispatcher records a carry-over acknowledgement under the new
// identity so real progress is not lost.
type Receipt struct {
	Partition  PartitionID
	Kind       ReceiptKind
	Through    Position
	Generation uint64
	Epoch      uint64
	Session    uint64
}

// ReceiptStore is the durable sink for receipts. The default in-memory store
// is enough for embedding in a single process; hosts that need real durability
// can provide their own implementation. Implementations must be safe for
// concurrent use and must retain every appended receipt.
type ReceiptStore interface {
	Append(r Receipt) error
	Receipts(part PartitionID) []Receipt
}

// MemoryStore is an in-memory ReceiptStore. It is safe for concurrent use.
type MemoryStore struct {
	mu     sync.Mutex
	byPart map[PartitionID][]Receipt
}

// NewMemoryStore returns an empty in-memory receipt store.
func NewMemoryStore() *MemoryStore {
	return &MemoryStore{byPart: make(map[PartitionID][]Receipt)}
}

// Append records a receipt.
func (m *MemoryStore) Append(r Receipt) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.byPart[r.Partition] = append(m.byPart[r.Partition], r)
	return nil
}

// Receipts returns a copy of every receipt recorded for a partition, in
// insertion order.
func (m *MemoryStore) Receipts(part PartitionID) []Receipt {
	m.mu.Lock()
	defer m.mu.Unlock()
	src := m.byPart[part]
	out := make([]Receipt, len(src))
	copy(out, src)
	return out
}
