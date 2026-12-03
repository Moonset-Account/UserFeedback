// Package caplru implements an incremental whole-object LRU capacity
// analysis library for object-storage capacity evaluation.
//
// The required capacity domain is every integer cache capacity in
// [1, 2^40]. For a fixed access sequence the library computes the coarsest
// (minimum-count) partition of that domain into contiguous intervals on
// which three observables are identical at every capacity:
//
//   - total LRU hit count,
//   - total origin-fetched bytes (counted only on misses, at the access's
//     current size),
//   - the final resident LRU order (least-recently-used first).
//
// The partition is found by exact boundary discovery rather than by running
// one simulation per capacity: with at most ten distinct keys the only
// capacity-dependent decision thresholds are individual object sizes and
// sums of current-version object sizes along the LRU order.
//
// The versioned Library supports batched ingestion, size corrections of
// earlier accesses, and branching from saved versions; every old version
// keeps answering point queries.
package caplru

import (
	"fmt"
	"math"
)

// MaxCapacity is the inclusive upper bound of the mandated capacity domain:
// 2^40 = 1_099_511_627_776.
const MaxCapacity int64 = 1 << 40

// Domain is an inclusive integer capacity interval [Lo, Hi].
type Domain struct {
	Lo int64
	Hi int64
}

// DefaultDomain returns the mandated domain [1, 2^40].
func DefaultDomain() Domain { return Domain{Lo: 1, Hi: MaxCapacity} }

// Validate reports whether the domain is inside the supported range.
func (d Domain) Validate() error {
	if d.Lo < 1 {
		return fmt.Errorf("caplru: domain Lo must be >= 1, got %d", d.Lo)
	}
	if d.Hi < d.Lo {
		return fmt.Errorf("caplru: domain Hi (%d) is smaller than Lo (%d)", d.Hi, d.Lo)
	}
	if d.Hi > MaxCapacity {
		return fmt.Errorf("caplru: domain Hi must be <= 2^40 (%d), got %d", MaxCapacity, d.Hi)
	}
	return nil
}

func (d Domain) contains(c int64) bool { return c >= d.Lo && c <= d.Hi }

// Event is one access to object Key carrying the object's current byte Size
// at the time of the access. Size is the version that must be inserted (or
// used for origin accounting on a miss).
type Event struct {
	// ID is an optional stable identity used by size corrections. Events
	// with an empty ID receive a unique library-assigned ID when a Batch is
	// applied through a Library.
	ID string
	// Key identifies the object. At most ten distinct keys are expected by
	// the problem, but the engine does not enforce the limit.
	Key string
	// Size is the current object size in bytes; it must be non-negative and
	// fits int64.
	Size int64
}

// Signature is the capacity-dependent result of replaying one event
// sequence: cumulative hits, cumulative origin bytes, and the final
// resident order from least-recently-used to most-recently-used.
type Signature struct {
	Hits        int64
	OriginBytes int64
	Order       []string
}

// Result is the outcome of a single-capacity replay.
type Result struct {
	Signature
}

func cloneSignature(s Signature) Signature {
	// Normalize an empty order to a non-nil slice so callers observe a
	// stable representation (and JSON encodes [] rather than null).
	if len(s.Order) == 0 {
		s.Order = []string{}
		return s
	}
	s.Order = append(make([]string, 0, len(s.Order)), s.Order...)
	return s
}

// validateEvents checks the static well-formedness of an event sequence.
func validateEvents(events []Event) error {
	for i, e := range events {
		if e.Key == "" {
			return fmt.Errorf("caplru: event %d has an empty key", i)
		}
		if e.Size < 0 {
			return fmt.Errorf("caplru: event %d (key %q) has negative size %d", i, e.Key, e.Size)
		}
	}
	return nil
}

// satAddNonNeg adds two non-negative int64 values, saturating at
// math.MaxInt64 instead of overflowing. All capacities handled here are at
// most 2^40, so a saturated value is always safely "larger than capacity".
func satAddNonNeg(a, b int64) int64 {
	if a > math.MaxInt64-b {
		return math.MaxInt64
	}
	return a + b
}

// entry is one resident object version in the LRU list. The slice index is
// the recency position: index 0 is the least-recently-used entry.
type entry struct {
	key  string
	size int64
}

// replayState is the mutable state of one whole-object LRU replay.
type replayState struct {
	capacity int64
	lru      []*entry // LRU -> MRU
	used     int64    // sum of sizes of resident entries (exact; bounded by Keys*capacity)
	hits     int64
	bytes    int64

	// onCut, when non-nil, receives every local decision threshold
	// discovered along the trajectory (used by Analyze's fixed-point
	// exploration). When nil the replay is a plain point query.
	onCut func(capacityThreshold int64)
}

func newReplayState(capacity int64) *replayState {
	return &replayState{capacity: capacity}
}

// emitCut reports a local capacity threshold to the exploration sink.
func (s *replayState) emitCut(t int64) {
	if s.onCut != nil {
		s.onCut(t)
	}
}

// findIndex returns the index of key in the LRU list, or -1.
func (s *replayState) findIndex(key string) int {
	for i, e := range s.lru {
		if e.key == key {
			return i
		}
	}
	return -1
}

// step replays one access and returns whether the key was resident BEFORE
// the access (the hit definition used by the specification).
func (s *replayState) step(e Event) bool {
	idx := s.findIndex(e.Key)
	hit := idx >= 0

	// A hit first removes the old version; the freed bytes and LRU position
	// are gone before the new version is considered.
	if hit {
		s.hits++
		old := s.lru[idx]
		s.used -= old.size
		s.lru = append(s.lru[:idx], s.lru[idx+1:]...)
	}

	// Only misses fetch from origin, charged at this access's current size.
	// This includes misses whose object is subsequently bypassed.
	if !hit {
		s.bytes += e.Size
	}

	// A single object larger than the capacity can never be made to fit by
	// evicting other objects: bypass it directly. Any old version of this
	// key was already removed above (this is the "clear its old version"
	// rule); all other residents are untouched.
	if e.Size > s.capacity {
		// The bypass/insert decision flips at capacity == e.Size.
		s.emitCut(e.Size)
		return hit
	}

	// Emit every local eviction boundary for the state that exists after
	// removing the accessed key's old version. Let q[0..m-1] be the
	// remaining LRU list (LRU first) with weights w[j]. Inserting size
	// s after evicting the prefix q[0..e-1] is feasible exactly when
	// F(e) = s + sum_{j=e..m-1} w[j] <= C. The minimal eviction count
	// changes at each F(e), so every F(e) is a candidate segment start.
	acc := e.Size // F(m) = s (evict every other resident)
	s.emitCut(acc)
	for j := len(s.lru) - 1; j >= 0; j-- {
		acc = satAddNonNeg(acc, s.lru[j].size) // now F(j)
		s.emitCut(acc)
	}

	// Evict LRU entries until the new version fits. Because e.Size <=
	// capacity, evicting all other residents always terminates the loop.
	for len(s.lru) > 0 && satAddNonNeg(s.used, e.Size) > s.capacity {
		victim := s.lru[0]
		s.used -= victim.size
		s.lru = s.lru[1:]
	}

	// Insert the new version at the most-recently-used end.
	s.lru = append(s.lru, &entry{key: e.Key, size: e.Size})
	s.used += e.Size
	return hit
}

func (s *replayState) signature() Signature {
	order := make([]string, 0, len(s.lru))
	for _, e := range s.lru {
		order = append(order, e.key)
	}
	return Signature{Hits: s.hits, OriginBytes: s.bytes, Order: order}
}

// replay runs a full sequence at one fixed capacity.
func replay(events []Event, capacity int64) Result {
	s := newReplayState(capacity)
	for _, e := range events {
		s.step(e)
	}
	return Result{Signature: s.signature()}
}

// ReplayAt replays events once at the given capacity and returns the exact
// signature. It is the direct point-query / oracle-style entry point and
// never performs a capacity sweep.
func ReplayAt(events []Event, capacity int64) (Result, error) {
	if err := validateEvents(events); err != nil {
		return Result{}, err
	}
	if capacity < 1 || capacity > MaxCapacity {
		return Result{}, fmt.Errorf("caplru: capacity must be in [1, 2^40], got %d", capacity)
	}
	return replay(events, capacity), nil
}

// Replayer is the stateful, incremental streaming form of the LRU replay
// for one fixed capacity. Call Step once per access in arrival order; the
// internal LRU state carries across calls, so a stream or a saved replay
// checkpoint can be continued without replaying history.
type Replayer struct {
	st *replayState
}

// NewReplayer creates a Replayer for capacity.
func NewReplayer(capacity int64) (*Replayer, error) {
	if capacity < 1 || capacity > MaxCapacity {
		return nil, fmt.Errorf("caplru: capacity must be in [1, 2^40], got %d", capacity)
	}
	return &Replayer{st: newReplayState(capacity)}, nil
}

// Step processes one access and reports whether the key was resident before
// the access (the hit definition). It validates the event before mutating
// state.
func (r *Replayer) Step(e Event) (hit bool, err error) {
	if e.Key == "" {
		return false, fmt.Errorf("caplru: event has an empty key")
	}
	if e.Size < 0 {
		return false, fmt.Errorf("caplru: event for key %q has negative size %d", e.Key, e.Size)
	}
	return r.st.step(e), nil
}

// Signature returns the cumulative signature of all steps so far.
func (r *Replayer) Signature() Signature { return cloneSignature(r.st.signature()) }

// UsedBytes returns the number of bytes currently resident.
func (r *Replayer) UsedBytes() int64 { return r.st.used }
