// Package window implements a shardable, mergeable event-time windowing
// operator that answers exact rational quantile queries over the retained
// measurements.
//
// Semantics (see README.md for the full rationale):
//
//   - Every measurement has a stable sample identity (partition + sample id),
//     a monotonically increasing revision number, an event time and a value.
//   - Revisions may arrive out of order: only the highest revision of a given
//     sample identity is ever counted. A revision with the same number but
//     different content is reported as an explicit conflict instead of being
//     silently applied.
//   - A revision may change both the event time and the value. A withdraw
//     revision removes the sample (until an even higher revision re-issues it).
//   - Each partition retains samples whose event time lies in
//     [watermark-size, watermark). Once a sample has left the window, a late
//     revision for its identity can never resurrect it.
//   - Ties on value are broken by the stable sample id, so ordering and ranks
//     never depend on arrival order or input block boundaries.
//   - Operators fed with arbitrarily interleaved/split input blocks can be
//     merged back into an equivalent single operator; quantile ranks, source
//     ids and interpolated scores are identical.
package window

import (
	"errors"
	"math/big"
	"sort"
)

// SampleID is the stable identity of a measurement within a partition.
type SampleID uint64

// Revision is a monotonically increasing version number for a sample.
type Revision uint64

// Op selects what a record does to its sample identity.
type Op int

const (
	// Upsert inserts or revises a measurement (carries a value).
	Upsert Op = iota
	// Withdraw revokes the measurement for the sample identity.
	Withdraw
)

// Record is one input event: an upsert or a withdraw for a sample identity.
//
// A correction is simply an Upsert with a higher Revision; it may change both
// EventTime and Value. Value is ignored for Withdraw records.
type Record struct {
	ID        SampleID
	Revision  Revision
	EventTime int64
	Op        Op
	// Value is the measured value, required (non-nil) for Upsert.
	Value *big.Rat
}

// Errors reported by Operator.Ingest and Merge.
var (
	// ErrUpsertMissingValue is returned when an Upsert record carries no value.
	ErrUpsertMissingValue = errors.New("window: upsert record is missing a value")
	// ErrBadQuantile is returned when a quantile is not in [0, 1].
	ErrBadQuantile = errors.New("window: quantile must be between 0 and 1 inclusive")
	// ErrEmptyPartition is returned when a quantile is queried with no samples.
	ErrEmptyPartition = errors.New("window: partition has no retained samples")
	// ErrUnknownPartition is returned when a queried partition was never seen.
	ErrUnknownPartition = errors.New("window: unknown partition")
	// ErrWindowSizeMismatch is returned when merging operators whose windows
	// were created with different sizes.
	ErrWindowSizeMismatch = errors.New("window: cannot merge operators with different window sizes")
)

// Conflict describes a record that was rejected because another record with
// the same sample id and revision but different content had already won.
type Conflict struct {
	Partition string
	Incoming  Record
	Existing  Record
}

// Operator is the shardable windowing operator. The zero value is not usable;
// create one with New.
type Operator struct {
	windowSize int64
	partitions map[string]*partition
	conflicts  []Conflict
}

// partition holds the materialized state of one keyed partition.
type partition struct {
	// watermark is the current event-time watermark. A value of nil means the
	// watermark was never advanced; nothing is evicted in that state.
	watermark *int64
	// entries holds the winning record per sample identity (retained or
	// withdrawn-but-still-revisable).
	entries map[SampleID]Record
	// retired holds identities that have left the window; late revisions for
	// these identities are dropped and can never resurrect the sample.
	retired map[SampleID]struct{}
}

// New creates an Operator retaining the last size event-time units of each
// partition. size must be positive.
func New(size int64) *Operator {
	if size <= 0 {
		panic("window: window size must be positive")
	}
	return &Operator{
		windowSize: size,
		partitions: make(map[string]*partition),
	}
}

// Ingest applies one record to a partition. It returns true when the record
// became the new winning revision, and false when it was ignored as an older
// revision, an idempotent duplicate, or a late event for an identity that has
// already been sealed after leaving the window.
//
// Same-revision/different-content records are not silently applied: the
// deterministic content-smallest record wins and the divergence is collected
// and exposed through Conflicts.
func (o *Operator) Ingest(partitionKey string, r Record) (bool, error) {
	if r.Op == Upsert && r.Value == nil {
		return false, ErrUpsertMissingValue
	}
	p := o.get(partitionKey)

	if _, dead := p.retired[r.ID]; dead {
		// The identity already left the window: nothing can resurrect it.
		return false, nil
	}

	existing, ok := p.entries[r.ID]
	winner := r
	if ok {
		switch {
		case r.Revision < existing.Revision:
			// Out-of-order older revision: the highest revision still wins.
			return false, nil
		case r.Revision == existing.Revision:
			if sameContent(existing, r) {
				// Idempotent duplicate of the exact same revision.
				return false, nil
			}
			// Same revision, different content: report the conflict
			// explicitly. Resolution is deterministic (content-smallest
			// wins) on every path, including Merge, so splitting the
			// conflicting records across shards cannot change the result.
			o.conflicts = append(o.conflicts, Conflict{
				Partition: partitionKey,
				Incoming:  cloneRecord(r),
				Existing:  cloneRecord(existing),
			})
			if contentCmp(existing, r) < 0 {
				winner = existing
			}
		}
	}

	applied := !ok || !sameContent(existing, winner)
	// Store the winning revision regardless of where its event time sits
	// relative to the current watermark. Sealing is driven exclusively by
	// watermark advancement (see AdvanceWatermark): a record arriving late but
	// before its identity is sealed is simply invisible until the next advance
	// retires it. Basing retirement on arrival order would make the final state
	// depend on how records were split across input blocks.
	p.entries[r.ID] = cloneRecord(winner)
	return applied, nil
}

// AdvanceWatermark moves a partition's watermark forward. Watermarks never go
// backwards; a smaller argument than the current watermark is ignored. Every
// sample whose event time is now below watermark-size is evicted and its
// identity is sealed against late revisions.
func (o *Operator) AdvanceWatermark(partitionKey string, watermark int64) {
	p := o.get(partitionKey)
	if p.watermark != nil && watermark <= *p.watermark {
		return
	}
	p.watermark = new(int64)
	*p.watermark = watermark

	lower := saturatingSub(watermark, o.windowSize)
	for id, rec := range p.entries {
		if rec.EventTime < lower {
			delete(p.entries, id)
			p.retired[id] = struct{}{}
		}
	}
}

// Sample is one retained measurement exposed by a quantile query.
type Sample struct {
	ID        SampleID
	Revision  Revision
	EventTime int64
	Value     *big.Rat
}

// QuantileResult is the exact answer to a quantile query.
//
// The retained samples are ordered by (value, id); rank is the 0-based
// interpolation position rank = q * (n-1), kept as an exact rational. The two
// bracketing raw samples clamp the target rank: Lo is the sample at floor(rank)
// and Hi the sample at ceil(rank). Score is the exact linear interpolation
// between their values. When n == 1, or the rank is integral, Lo and Hi are
// the same sample and Score equals its value.
type QuantileResult struct {
	N      int
	Quant  *big.Rat // the requested quantile q
	Rank   *big.Rat // q * (n-1)
	LoRank int      // floor(rank)
	HiRank int      // ceil(rank)
	Lo     Sample   // raw sample bracketing the rank from below
	Hi     Sample   // raw sample bracketing the rank from above
	Score  *big.Rat // exact interpolated score
}

// Query returns the exact rational quantile of a partition.
func (o *Operator) Query(partitionKey string, q *big.Rat) (*QuantileResult, error) {
	if q == nil || q.Cmp(big.NewRat(0, 1)) < 0 || q.Cmp(big.NewRat(1, 1)) > 0 {
		return nil, ErrBadQuantile
	}
	if _, ok := o.partitions[partitionKey]; !ok {
		return nil, ErrUnknownPartition
	}

	samples := o.Samples(partitionKey)
	if len(samples) == 0 {
		return nil, ErrEmptyPartition
	}
	sort.Slice(samples, func(i, j int) bool {
		if c := samples[i].Value.Cmp(samples[j].Value); c != 0 {
			return c < 0
		}
		return samples[i].ID < samples[j].ID
	})

	n := len(samples)
	rank := new(big.Rat).Mul(q, big.NewRat(int64(n-1), 1))

	num := rank.Num()
	den := rank.Denom()
	floorNum := new(big.Int).Quo(num, den)
	if !floorNum.IsInt64() {
		// Unreachable for in-memory sample counts, but keep the contract honest.
		return nil, errors.New("window: rank overflow")
	}
	loIdx := int(floorNum.Int64())
	hiIdx := loIdx
	rem := new(big.Int).Mod(num, den)
	if rem.Sign() != 0 {
		hiIdx = loIdx + 1
	}

	lo := samples[loIdx]
	hi := samples[hiIdx]
	weight := new(big.Rat).SetFrac(rem, den) // fractional part of rank
	// score = lo.value + weight*(hi.value-lo.value)
	diff := new(big.Rat).Sub(hi.Value, lo.Value)
	score := new(big.Rat).Add(lo.Value, new(big.Rat).Mul(weight, diff))

	return &QuantileResult{
		N:      n,
		Quant:  new(big.Rat).Set(q),
		Rank:   rank,
		LoRank: loIdx,
		HiRank: hiIdx,
		Lo:     lo,
		Hi:     hi,
		Score:  score,
	}, nil
}

// Samples returns the currently retained samples of a partition sorted by
// (value, id). Withdraw revisions, evicted identities and records that are
// currently outside the half-open window [watermark-size, watermark) are
// excluded: a record ahead of the watermark is stored but not visible until
// the watermark reaches it.
func (o *Operator) Samples(partitionKey string) []Sample {
	p, ok := o.partitions[partitionKey]
	if !ok {
		return nil
	}
	out := make([]Sample, 0, len(p.entries))
	for _, rec := range p.entries {
		if rec.Op != Upsert {
			continue
		}
		if p.watermark != nil && !inWindow(rec.EventTime, *p.watermark, o.windowSize) {
			continue
		}
		out = append(out, Sample{
			ID:        rec.ID,
			Revision:  rec.Revision,
			EventTime: rec.EventTime,
			Value:     new(big.Rat).Set(rec.Value),
		})
	}
	sort.Slice(out, func(i, j int) bool {
		if c := out[i].Value.Cmp(out[j].Value); c != 0 {
			return c < 0
		}
		return out[i].ID < out[j].ID
	})
	return out
}

// Merge folds another operator with the same window size into o. Afterwards o
// is equivalent to an operator that ingested every record seen by either side.
//
// Per sample identity only the highest revision survives. Equal revisions with
// differing content are resolved deterministically (the content-smallest
// record wins) and reported through Conflicts, so the merge outcome is
// independent of how records were split across inputs.
//
// Sealing is never triggered by a merge: the retired sets are unioned and the
// watermark is the minimum of the two, while eviction is left to the next
// explicit AdvanceWatermark. This keeps Merge a pure join of shard state,
// commutative and associative regardless of block placement.
func (o *Operator) Merge(other *Operator) error {
	if other == nil {
		return nil
	}
	if other.windowSize != o.windowSize {
		return ErrWindowSizeMismatch
	}
	for key, p2 := range other.partitions {
		p1 := o.get(key)

		// Keep the earliest watermark: it never un-seals anything and leaves
		// eviction to the next explicit AdvanceWatermark.
		if p2.watermark != nil {
			if p1.watermark == nil || *p2.watermark < *p1.watermark {
				wm := *p2.watermark
				p1.watermark = &wm
			}
		}

		for id := range p2.retired {
			p1.retired[id] = struct{}{}
			delete(p1.entries, id)
		}

		for id, incoming := range p2.entries {
			if _, dead := p1.retired[id]; dead {
				continue
			}
			existing, ok := p1.entries[id]
			switch {
			case !ok:
				p1.entries[id] = cloneRecord(incoming)
			case incoming.Revision > existing.Revision:
				p1.entries[id] = cloneRecord(incoming)
			case incoming.Revision < existing.Revision:
				// Keep the already-known higher revision.
			default:
				if sameContent(existing, incoming) {
					continue
				}
				winner, loser := incoming, existing
				if contentCmp(existing, incoming) < 0 {
					winner, loser = existing, incoming
				}
				p1.entries[id] = cloneRecord(winner)
				o.conflicts = append(o.conflicts, Conflict{
					Partition: key,
					Incoming:  cloneRecord(loser),
					Existing:  cloneRecord(winner),
				})
			}
		}
	}
	return nil
}

// Conflicts returns all same-revision/different-content conflicts observed
// during ingest and merge.
func (o *Operator) Conflicts() []Conflict {
	out := make([]Conflict, len(o.conflicts))
	copy(out, o.conflicts)
	return out
}

// Partitions returns the sorted partition keys known to the operator.
func (o *Operator) Partitions() []string {
	keys := make([]string, 0, len(o.partitions))
	for k := range o.partitions {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

// WindowSize returns the configured event-time window size.
func (o *Operator) WindowSize() int64 { return o.windowSize }

// Watermark returns a partition's watermark. The second result is false until
// the watermark has been advanced at least once.
func (o *Operator) Watermark(partitionKey string) (int64, bool) {
	p, ok := o.partitions[partitionKey]
	if !ok || p.watermark == nil {
		return 0, false
	}
	return *p.watermark, true
}

// Retired reports whether a sample identity has been sealed after leaving the
// window.
func (o *Operator) Retired(partitionKey string, id SampleID) bool {
	p, ok := o.partitions[partitionKey]
	if !ok {
		return false
	}
	_, dead := p.retired[id]
	return dead
}

func (o *Operator) get(key string) *partition {
	p, ok := o.partitions[key]
	if !ok {
		p = &partition{
			entries: make(map[SampleID]Record),
			retired: make(map[SampleID]struct{}),
		}
		o.partitions[key] = p
	}
	return p
}

// inWindow reports whether eventTime belongs to [wm-size, wm).
func inWindow(eventTime, wm, size int64) bool {
	lower := saturatingSub(wm, size)
	return eventTime >= lower && eventTime < wm
}

func saturatingSub(a, b int64) int64 {
	r := a - b
	if (a^b)&(a^r) < 0 {
		// Signed subtraction overflow: clamp to the range boundary.
		if b > 0 {
			return minInt64
		}
		return maxInt64
	}
	return r
}

const (
	minInt64 = -1 << 63
	maxInt64 = 1<<63 - 1
)

func cloneRecord(r Record) Record {
	c := r
	if r.Value != nil {
		c.Value = new(big.Rat).Set(r.Value)
	}
	return c
}

// sameContent compares every field that is not the identity/revision, so a
// re-delivery of an identical revision is idempotent while any divergence is a
// conflict.
func sameContent(a, b Record) bool {
	if a.Op != b.Op || a.EventTime != b.EventTime {
		return false
	}
	if a.Op == Withdraw {
		return true
	}
	return a.Value.Cmp(b.Value) == 0
}

// contentCmp gives conflicts a deterministic total order independent of map
// iteration and arrival order: event time, then upsert-before-withdraw, then
// value.
func contentCmp(a, b Record) int {
	if a.EventTime != b.EventTime {
		if a.EventTime < b.EventTime {
			return -1
		}
		return 1
	}
	if a.Op != b.Op {
		if a.Op == Upsert {
			return -1
		}
		return 1
	}
	if a.Op == Upsert {
		return a.Value.Cmp(b.Value)
	}
	return 0
}
