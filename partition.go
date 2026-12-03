package caplru

import (
	"fmt"
	"sort"
)

// Interval is one contiguous inclusive capacity range [Lo, Hi] on which the
// whole signature (Hits, OriginBytes, Order) is constant.
type Interval struct {
	Lo  int64
	Hi  int64
	Sig Signature
}

// Report is the minimal partition of a Domain into constant-signature
// intervals, together with point-query support.
type Report struct {
	domain    Domain
	intervals []Interval
}

// Domain returns the domain covered by the report.
func (r *Report) Domain() Domain { return r.domain }

// Intervals returns a defensive copy of the minimal contiguous intervals
// covering the report domain, ordered by capacity. Adjacent intervals always
// have different signatures; every interval's signature holds at every
// capacity in [Lo, Hi].
func (r *Report) Intervals() []Interval {
	out := make([]Interval, len(r.intervals))
	for i, iv := range r.intervals {
		iv.Sig = cloneSignature(iv.Sig)
		out[i] = iv
	}
	return out
}

// Query returns the exact signature at a single capacity by locating the
// containing interval. It is equivalent to ReplayAt(events, capacity) for
// the sequence used to build the report.
func (r *Report) Query(capacity int64) (Signature, error) {
	if !r.domain.contains(capacity) {
		return Signature{}, fmt.Errorf(
			"caplru: capacity %d outside report domain [%d, %d]",
			capacity, r.domain.Lo, r.domain.Hi)
	}
	i := sort.Search(len(r.intervals), func(i int) bool {
		return r.intervals[i].Lo > capacity
	}) - 1
	if i < 0 || i >= len(r.intervals) {
		return Signature{}, fmt.Errorf("caplru: no interval contains capacity %d", capacity)
	}
	return cloneSignature(r.intervals[i].Sig), nil
}

// sameSignature reports whether two signatures are equal item by item,
// including the exact final resident order.
func sameSignature(a, b Signature) bool {
	if a.Hits != b.Hits || a.OriginBytes != b.OriginBytes {
		return false
	}
	if len(a.Order) != len(b.Order) {
		return false
	}
	for i := range a.Order {
		if a.Order[i] != b.Order[i] {
			return false
		}
	}
	return true
}

// mergeIntervals joins adjacent raw segments that carry the same signature.
// The input must be sorted, contiguous and non-overlapping. The result is
// the coarsest (minimum-count) partition into constant-signature intervals.
func mergeIntervals(raw []Interval) []Interval {
	if len(raw) == 0 {
		return nil
	}
	out := make([]Interval, 0, len(raw))
	out = append(out, raw[0])
	for _, iv := range raw[1:] {
		last := &out[len(out)-1]
		if last.Hi+1 == iv.Lo && sameSignature(last.Sig, iv.Sig) {
			last.Hi = iv.Hi
			continue
		}
		out = append(out, iv)
	}
	return out
}

// Analyze computes the minimal constant-signature partition of domain for
// the given access sequence without simulating every capacity.
//
// Algorithm:
//
//  1. Maintain a set of candidate segment starts (cuts), initially
//     {domain.Lo}, and a worklist of cuts whose trajectories have not yet
//     been inspected.
//  2. For a cut c, run the ordinary LRU replay at capacity c while also
//     collecting every local decision threshold on that trajectory: the
//     bypass boundary s_i and all eviction-prefix boundaries
//     F(e) = s_i + sum of suffix resident sizes.
//  3. Every in-domain threshold not yet known becomes a new cut and is
//     queued. The process reaches a fixed point: for every cut the complete
//     set of local thresholds of its trajectory is itself a cut.
//  4. Between two consecutive cuts the entire replay trace is identical
//     (induction over events: all capacity comparisons have their flip
//     points in the cut set), hence the signature is constant on each raw
//     segment.
//  5. Merge adjacent raw segments with equal signatures. Because every
//     genuine signature change lies at a cut, the merged result is exactly
//     the minimum partition required by the specification.
//
// The number of replays is the number of distinct boundary regions actually
// reachable; with at most ten keys it is small even though the capacity range
// is 2^40.
func Analyze(events []Event, domain Domain) (*Report, error) {
	if err := domain.Validate(); err != nil {
		return nil, err
	}
	if err := validateEvents(events); err != nil {
		return nil, err
	}

	cutSet := map[int64]struct{}{domain.Lo: {}}
	work := []int64{domain.Lo}
	sigAt := make(map[int64]Signature)

	for len(work) > 0 {
		c := work[len(work)-1]
		work = work[:len(work)-1]
		if _, done := sigAt[c]; done {
			continue
		}

		// Replay at c and feed every local threshold straight into the
		// fixed-point cut set. New in-domain cuts are queued for inspection.
		s := newReplayState(c)
		s.onCut = func(t int64) {
			if t < domain.Lo || t > domain.Hi {
				return
			}
			if _, known := cutSet[t]; known {
				return
			}
			cutSet[t] = struct{}{}
			work = append(work, t)
		}
		for _, e := range events {
			s.step(e)
		}
		sigAt[c] = cloneSignature(s.signature())
	}

	cuts := make([]int64, 0, len(cutSet))
	for c := range cutSet {
		cuts = append(cuts, c)
	}
	sort.Slice(cuts, func(i, j int) bool { return cuts[i] < cuts[j] })

	raw := make([]Interval, 0, len(cuts))
	for i, c := range cuts {
		hi := domain.Hi
		if i+1 < len(cuts) {
			hi = cuts[i+1] - 1
		}
		raw = append(raw, Interval{Lo: c, Hi: hi, Sig: sigAt[c]})
	}

	return &Report{domain: domain, intervals: mergeIntervals(raw)}, nil
}

// AnalyzeDefault is Analyze over the mandated domain [1, 2^40].
func AnalyzeDefault(events []Event) (*Report, error) {
	return Analyze(events, DefaultDomain())
}
