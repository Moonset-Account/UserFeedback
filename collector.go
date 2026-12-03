package clocksync

import (
	"sort"
	"sync"
)

// roundAssembly holds the six slots of one round.
type roundAssembly struct {
	round  int64
	values [6]int64
	set    [6]bool
}

func (a *roundAssembly) complete() bool {
	for _, ok := range a.set {
		if !ok {
			return false
		}
	}
	return true
}

func (a *roundAssembly) missing() []Field {
	var out []Field
	for i, ok := range a.set {
		if !ok {
			out = append(out, Field(i+1))
		}
	}
	return out
}

// Stats reports ingestion counters for a Collector.
type Stats struct {
	// Receipts is the number of Add calls that carried a known field and
	// were processed (including identical duplicates).
	Receipts int
	// Duplicates is the number of repeated (Round, Field) receipts whose
	// value matched the stored one.
	Duplicates int
	// Rounds is the number of distinct round numbers seen.
	Rounds int
	// CompleteRounds is the number of rounds holding all six slots.
	CompleteRounds int
	// PendingRounds is the number of rounds still missing at least one slot.
	PendingRounds int
}

// Collector assembles Receipts into Samples. It is safe for concurrent use.
//
// Receipts may arrive in arbitrary order and rounds may interleave. An
// identical repeat of an already stored (Round, Field, Value) is counted as
// a duplicate and changes nothing; a repeat with a different value returns
// *ReceiptConflictError and leaves the stored value untouched. A round yields
// exactly one Sample once all six slots are present.
type Collector struct {
	mu sync.Mutex

	rounds map[int64]*roundAssembly

	receipts   int
	duplicates int
}

// NewCollector creates an empty Collector.
func NewCollector() *Collector {
	return &Collector{rounds: make(map[int64]*roundAssembly)}
}

// Add ingests one receipt.
func (c *Collector) Add(r Receipt) error {
	if !r.Field.Valid() {
		return ErrInvalidField
	}
	idx := int(r.Field) - 1

	c.mu.Lock()
	defer c.mu.Unlock()

	a, ok := c.rounds[r.Round]
	if !ok {
		a = &roundAssembly{round: r.Round}
		c.rounds[r.Round] = a
	}

	c.receipts++
	if a.set[idx] {
		if a.values[idx] == r.Value {
			c.duplicates++
			return nil
		}
		return &ReceiptConflictError{
			Round:    r.Round,
			Field:    r.Field,
			Existing: a.values[idx],
			Incoming: r.Value,
		}
	}

	a.values[idx] = r.Value
	a.set[idx] = true
	return nil
}

// AddAll ingests receipts in slice order, stopping at the first error.
func (c *Collector) AddAll(rs []Receipt) error {
	for _, r := range rs {
		if err := c.Add(r); err != nil {
			return err
		}
	}
	return nil
}

// Samples returns every complete round as a Sample, sorted by round number.
// Incomplete rounds are omitted; use PendingRounds / MissingFields to inspect
// them. Exactly one Sample is returned per complete round regardless of how
// many duplicate receipts arrived.
func (c *Collector) Samples() []Sample {
	c.mu.Lock()
	defer c.mu.Unlock()

	out := make([]Sample, 0, len(c.rounds))
	for _, a := range c.rounds {
		if !a.complete() {
			continue
		}
		out = append(out, assemblyToSample(a))
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Round < out[j].Round })
	return out
}

// Sample returns the assembled sample for round when all slots are present.
func (c *Collector) Sample(round int64) (Sample, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()

	a, ok := c.rounds[round]
	if !ok || !a.complete() {
		return Sample{}, false
	}
	return assemblyToSample(a), true
}

// PendingRounds returns round numbers that have at least one slot but are
// missing others, sorted ascending.
func (c *Collector) PendingRounds() []int64 {
	c.mu.Lock()
	defer c.mu.Unlock()

	var out []int64
	for round, a := range c.rounds {
		if !a.complete() {
			out = append(out, round)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

// MissingFields returns the unset slots for a round, in canonical field
// order. It returns nil for unknown or complete rounds.
func (c *Collector) MissingFields(round int64) []Field {
	c.mu.Lock()
	defer c.mu.Unlock()

	a, ok := c.rounds[round]
	if !ok {
		return nil
	}
	return a.missing()
}

// Stats returns ingestion counters.
func (c *Collector) Stats() Stats {
	c.mu.Lock()
	defer c.mu.Unlock()

	st := Stats{Receipts: c.receipts, Duplicates: c.duplicates, Rounds: len(c.rounds)}
	for _, a := range c.rounds {
		if a.complete() {
			st.CompleteRounds++
		} else {
			st.PendingRounds++
		}
	}
	return st
}

func assemblyToSample(a *roundAssembly) Sample {
	return Sample{
		Round: a.round,
		T1:    a.values[FieldMasterSend-1],
		T2:    a.values[FieldSlaveReceive-1],
		T3:    a.values[FieldSlaveSend-1],
		T4:    a.values[FieldMasterReceive-1],
		Cf:    a.values[FieldForwardResidence-1],
		Cb:    a.values[FieldBackwardResidence-1],
	}
}

// Synthesize is a convenience that feeds all receipts into a fresh Collector
// and returns the complete samples sorted by round. An identical duplicate is
// collapsed; a conflicting repeat or invalid field aborts with the typed
// error. Rounds that are not yet complete are simply not returned (the
// corrections may still be in flight).
func Synthesize(receipts []Receipt) ([]Sample, error) {
	c := NewCollector()
	if err := c.AddAll(receipts); err != nil {
		return nil, err
	}
	return c.Samples(), nil
}

// MergeSamples deduplicates an already assembled sample list by round number.
// Identical samples for the same round collapse to one; two different
// samples sharing a round return *IncompatibleError with
// ConflictDuplicateRound. The returned slice is sorted by round.
func MergeSamples(samples []Sample) ([]Sample, error) {
	byRound := make(map[int64]Sample, len(samples))
	var order []int64
	for _, s := range samples {
		prev, ok := byRound[s.Round]
		if !ok {
			byRound[s.Round] = s
			order = append(order, s.Round)
			continue
		}
		if prev != s {
			return nil, &IncompatibleError{Reasons: []Conflict{{
				Code:    ConflictDuplicateRound,
				Round:   s.Round,
				Message: "two different samples share the same round number",
			}}}
		}
	}
	sort.Slice(order, func(i, j int) bool { return order[i] < order[j] })
	out := make([]Sample, 0, len(order))
	for _, r := range order {
		out = append(out, byRound[r])
	}
	return out, nil
}
