package adpcmseam

import (
	"fmt"
	"sort"
)

// intervalInf is a sentinel used in backward preimage arithmetic; all real
// bounds are around ±60000, so these values never participate in overflowing
// arithmetic.
const (
	negInf64 int64 = -1 << 62
	posInf64 int64 = 1 << 62
)

func max64(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}

func min64(a, b int64) int64 {
	if a < b {
		return a
	}
	return b
}

func clamp64(v, lo, hi int64) int64 {
	if v < lo {
		return lo
	}
	if v > hi {
		return hi
	}
	return v
}

// StartSpec constrains the first segment's starting state.
//
// SampleLo/SampleHi are the inclusive integer range of possible starting
// samples supplied by the case. Index is the optional starting step index:
// nil means the index is unknown and every legal index is enumerated; a
// non-nil value fixes the starting index.
type StartSpec struct {
	SampleLo int32 `json:"sampleLo"`
	SampleHi int32 `json:"sampleHi"`
	Index    *int  `json:"index,omitempty"`
}

// Request is the complete seam-feasibility question.
type Request struct {
	// Rule is the coding rule. A nil Rule means DefaultRule (canonical IMA).
	Rule *Rule `json:"-"`
	// First is the segment ending at the claimed seam.
	First Segment `json:"first"`
	// Second is the segment continuing from the claimed seam.
	Second Segment `json:"second"`
	// Start is the first segment's starting sample range and optional index.
	Start StartSpec `json:"start"`
	// Witnesses are the error-bearing sample corroboration around the seam,
	// in any input order; results are order independent.
	Witnesses []Witness `json:"witnesses"`
}

// StartState is one concrete replayable starting state for segment one.
type StartState struct {
	Sample int32 `json:"sample"`
	Index  int   `json:"index"`
}

// SeamRange is one maximal, contiguous (in integer sample space) feasible set
// of seam states sharing one seam index.
//
// The same seam index may yield several disjoint SeamRange values (different
// starting-index trajectories can saturate or diverge and leave gaps); the
// report keeps them separate instead of collapsing them into one misleading
// interval.
type SeamRange struct {
	// Index is the step index at the seam (after the last code of segment 1).
	Index int `json:"index"`
	// SampleLo/SampleHi are the inclusive feasible seam-sample interval.
	SampleLo int32 `json:"sampleLo"`
	SampleHi int32 `json:"sampleHi"`
	// Witness is one concrete starting state that replays both segments and
	// satisfies every witness. Its produced seam state is Seam.
	Witness StartState `json:"witness"`
	// Seam is the concrete seam state produced by Witness.
	Seam State `json:"seam"`
	// StartLo/StartHi is the exact feasible starting-sample interval for the
	// trajectory that supplies Witness (fixed Witness.Index).
	StartLo int32 `json:"startLo"`
	StartHi int32 `json:"startHi"`
}

// Trajectory is the detailed solve result for one candidate starting index.
type Trajectory struct {
	// StartIndex is the candidate starting step index.
	StartIndex int `json:"startIndex"`
	// Feasible reports whether any starting sample satisfies all constraints.
	Feasible bool `json:"feasible"`
	// StartLo/StartHi is the feasible starting-sample interval.
	StartLo int32 `json:"startLo,omitempty"`
	StartHi int32 `json:"startHi,omitempty"`
	// SeamIndex is the deterministic seam index reached from StartIndex.
	SeamIndex int `json:"seamIndex,omitempty"`
	// SeamLo/SeamHi is the seam-sample image of the feasible start interval.
	SeamLo int32 `json:"seamLo,omitempty"`
	SeamHi int32 `json:"seamHi,omitempty"`
	// Witness is a verified replayable start when Feasible.
	Witness StartState `json:"witness,omitempty"`
}

// SeamPoint is one concrete feasible seam state paired with a starting state
// that replays both segments and satisfies all witnesses.
type SeamPoint struct {
	// Seam is the concrete seam state (sample, index).
	Seam State
	// Start is a starting state producing Seam and satisfying all evidence.
	Start StartState
}

// Report is the result of Analyze.
type Report struct {
	// Rule is the rule used for the analysis.
	Rule *Rule `json:"-"`
	// TotalCodes is len(First.Codes)+len(Second.Codes).
	TotalCodes int `json:"totalCodes"`
	// SeamAt is the timeline position of the seam (= len(First.Codes)).
	SeamAt int `json:"seamAt"`
	// Ranges are all feasible seam intervals, sorted by (Index, SampleLo).
	Ranges []SeamRange `json:"ranges"`
	// Trajectories is the per-starting-index detailed solve.
	Trajectories []Trajectory `json:"trajectories"`
	// Witnesses is the normalized witness set used.
	Witnesses []Witness `json:"witnesses"`

	// codes is the concatenated [first..., second...] code sequence, retained
	// so pointwise start lookup can replay the exact segments.
	codes []int
}

// Feasible reports whether at least one seam state survives all constraints.
func (rep *Report) Feasible() bool { return rep != nil && len(rep.Ranges) > 0 }

// CountSeamStates returns the number of concrete integer seam states represented
// by Ranges (interval widths summed across seam indices).
func (rep *Report) CountSeamStates() int64 {
	var n int64
	for _, rg := range rep.Ranges {
		n += int64(rg.SampleHi) - int64(rg.SampleLo) + 1
	}
	return n
}

// WitnessForSeam returns a starting state that replays both segments, satisfies
// every witness, and produces the requested concrete seam state. It returns
// false when the seam state is not part of the feasible report.
//
// The search uses the monotone, saturation-aware prefix map: for each
// candidate trajectory whose seam interval contains the target it binary
// searches the feasible start interval and then performs a full verified
// replay.
func (rep *Report) WitnessForSeam(sample int32, index int) (StartState, bool) {
	if rep == nil || rep.Rule == nil {
		return StartState{}, false
	}
	for _, tr := range rep.Trajectories {
		if !tr.Feasible || tr.SeamIndex != index {
			continue
		}
		if int64(sample) < int64(tr.SeamLo) || int64(sample) > int64(tr.SeamHi) {
			continue
		}
		// Lower-bound binary search on G(s)=prefix seam sample. G is
		// monotone non-decreasing for this affine-saturate rule.
		lo, hi := int64(tr.StartLo), int64(tr.StartHi)
		for lo < hi {
			mid := lo + (hi-lo)/2
			y := rep.prefixSeamSample(int32(mid), tr.StartIndex)
			if y < int64(sample) {
				lo = mid + 1
			} else {
				hi = mid
			}
		}
		s := int32(lo)
		if rep.prefixSeamSample(s, tr.StartIndex) != int64(sample) {
			continue
		}
		start := State{Sample: s, Index: tr.StartIndex}
		path, err := Replay(rep.Rule, rep.codes, start)
		if err != nil {
			continue
		}
		if path[rep.SeamAt] != (State{Sample: sample, Index: index}) {
			continue
		}
		if err := VerifyWitnesses(path, rep.Witnesses); err != nil {
			continue
		}
		return StartState{Sample: s, Index: tr.StartIndex}, true
	}
	return StartState{}, false
}

// prefixSeamSample evaluates only the first segment from the given start.
func (rep *Report) prefixSeamSample(startSample int32, startIndex int) int64 {
	s := startSample
	idx := startIndex
	for t := 0; t < rep.SeamAt; t++ {
		code := rep.codes[t]
		s = rep.Rule.ApplySample(s, idx, code)
		idx = rep.Rule.ApplyIndex(idx, code)
	}
	return int64(s)
}

// EachSeamState visits every concrete feasible seam state represented by the
// report together with a linked replayable start. Iteration stops early when
// yield returns false.
//
// The callback receives SeamPoint.Witness as the linked starting state; the
// linkage is additionally re-verified by WitnessForSeam.
func (rep *Report) EachSeamState(yield func(SeamPoint) bool) {
	if rep == nil {
		return
	}
	for _, rg := range rep.Ranges {
		for y := int64(rg.SampleLo); y <= int64(rg.SampleHi); y++ {
			start, ok := rep.WitnessForSeam(int32(y), rg.Index)
			if !ok {
				// Mathematically unreachable for ranges produced by Analyze;
				// skip rather than emit an unverifiable pairing.
				continue
			}
			if !yield(SeamPoint{
				Seam:  State{Sample: int32(y), Index: rg.Index},
				Start: start,
			}) {
				return
			}
		}
	}
}

// Analyze solves the seam-feasibility question.
//
// For every candidate starting index (the fixed one from Start.Index, or all
// legal indices when nil) it propagates the start range and every error band
// backwards through the exact saturation transitions. The feasible starting
// samples form an interval; their image at the seam is another interval.
// Intervals are then grouped by seam index and maximal adjacent/overlapping
// intervals are merged while genuine gaps are preserved as separate ranges.
func Analyze(req Request) (*Report, error) {
	r := req.Rule
	if r == nil {
		r = DefaultRule()
	}
	if err := r.validate(); err != nil {
		return nil, err
	}

	codes := make([]int, 0, len(req.First.Codes)+len(req.Second.Codes))
	codes = append(codes, req.First.Codes...)
	seamAt := len(codes)
	codes = append(codes, req.Second.Codes...)
	n := len(codes)

	for i, code := range codes {
		if !r.ValidCode(code) {
			return nil, fmt.Errorf("adpcmseam: code %d at timeline code index %d is outside valid range [0,%d]",
				code, i, len(r.IndexDelta)-1)
		}
	}

	if req.Start.SampleLo > req.Start.SampleHi {
		return nil, fmt.Errorf("adpcmseam: start sample range invalid: SampleLo=%d > SampleHi=%d",
			req.Start.SampleLo, req.Start.SampleHi)
	}
	if req.Start.SampleLo < r.SampleMin || req.Start.SampleHi > r.SampleMax {
		return nil, fmt.Errorf("adpcmseam: start sample range [%d,%d] lies outside rule saturation bounds [%d,%d]",
			req.Start.SampleLo, req.Start.SampleHi, r.SampleMin, r.SampleMax)
	}
	if req.Start.Index != nil {
		if *req.Start.Index < r.IndexMin || *req.Start.Index > r.IndexMax {
			return nil, fmt.Errorf("adpcmseam: start index %d outside legal range [%d,%d]",
				*req.Start.Index, r.IndexMin, r.IndexMax)
		}
	}
	for _, w := range req.Witnesses {
		if w.Error < 0 {
			return nil, fmt.Errorf("adpcmseam: witness %q has negative error %d", w.ID, w.Error)
		}
		if w.At < 0 || w.At > n {
			return nil, fmt.Errorf("adpcmseam: witness %q at position %d is outside timeline [0,%d]",
				w.ID, w.At, n)
		}
	}

	indices := make([]int, 0, r.IndexMax-r.IndexMin+1)
	if req.Start.Index != nil {
		indices = append(indices, *req.Start.Index)
	} else {
		for i := r.IndexMin; i <= r.IndexMax; i++ {
			indices = append(indices, i)
		}
	}

	rep := &Report{
		Rule:       r,
		TotalCodes: n,
		SeamAt:     seamAt,
		Witnesses:  append([]Witness(nil), req.Witnesses...),
		codes:      append([]int(nil), codes...),
	}

	var feasible []Trajectory
	for _, i0 := range indices {
		tr, ok := solveTrajectory(r, codes, seamAt, req.Start, req.Witnesses, i0)
		rep.Trajectories = append(rep.Trajectories, tr)
		if ok {
			feasible = append(feasible, tr)
		}
	}

	rep.Ranges = mergeSeamIntervals(feasible)
	return rep, nil
}

// solveTrajectory computes the exact feasible start interval and seam image
// for one fixed starting index. The index trajectory is independent of the
// sample because index updates depend only on codes and the starting index.
func solveTrajectory(r *Rule, codes []int, seamAt int, start StartSpec, witnesses []Witness, i0 int) (Trajectory, bool) {
	n := len(codes)
	tr := Trajectory{StartIndex: i0}

	indexAt := make([]int, n+1)
	offsetAt := make([]int64, n)
	indexAt[0] = i0
	for t := 0; t < n; t++ {
		offsetAt[t] = r.Offset(codes[t], indexAt[t])
		indexAt[t+1] = r.ApplyIndex(indexAt[t], codes[t])
	}

	loBound := int64(r.SampleMin)
	hiBound := int64(r.SampleMax)

	// allowed[t] is the current interval constraint on state sample x_t.
	allowedLo := make([]int64, n+1)
	allowedHi := make([]int64, n+1)
	for t := 0; t <= n; t++ {
		allowedLo[t] = loBound
		allowedHi[t] = hiBound
	}

	// The starting sample range constrains x_0.
	allowedLo[0] = max64(allowedLo[0], int64(start.SampleLo))
	allowedHi[0] = min64(allowedHi[0], int64(start.SampleHi))
	if allowedLo[0] > allowedHi[0] {
		return tr, false
	}

	// Intersect all direct witness bands at their timeline positions.
	for _, w := range witnesses {
		wLo := int64(w.Value) - int64(w.Error)
		wHi := int64(w.Value) + int64(w.Error)
		wLo = max64(wLo, loBound)
		wHi = min64(wHi, hiBound)
		if wLo > wHi {
			return tr, false
		}
		allowedLo[w.At] = max64(allowedLo[w.At], wLo)
		allowedHi[w.At] = min64(allowedHi[w.At], wHi)
		if allowedLo[w.At] > allowedHi[w.At] {
			return tr, false
		}
	}

	// Backward exact interval propagation. For x_{t+1}=clamp(x_t+c,A,B),
	// the predecessor set of an output band [cLo,cHi] is an interval.
	for t := n - 1; t >= 0; t-- {
		pLo, pHi := preimageBand(allowedLo[t+1], allowedHi[t+1], offsetAt[t], loBound, hiBound)
		newLo := max64(allowedLo[t], pLo)
		newHi := min64(allowedHi[t], pHi)
		if newLo > newHi {
			return tr, false
		}
		allowedLo[t], allowedHi[t] = newLo, newHi
	}

	if allowedLo[0] > allowedHi[0] {
		return tr, false
	}

	startLo := int32(allowedLo[0])
	startHi := int32(allowedHi[0])

	// Forward image of the feasible start interval at the seam. Every
	// transition is monotone with unit/saturated steps, so mapping the two
	// endpoints gives the exact integer interval image.
	seamLo64, seamHi64 := allowedLo[0], allowedHi[0]
	for t := 0; t < seamAt; t++ {
		seamLo64 = clamp64(seamLo64+offsetAt[t], loBound, hiBound)
		seamHi64 = clamp64(seamHi64+offsetAt[t], loBound, hiBound)
	}

	seamIndex := indexAt[seamAt]
	tr.Feasible = true
	tr.StartLo = startLo
	tr.StartHi = startHi
	tr.SeamIndex = seamIndex
	tr.SeamLo = int32(seamLo64)
	tr.SeamHi = int32(seamHi64)

	// Attach one concrete verified start: the lower endpoint of the exact
	// feasible interval. Replay the WHOLE two segments and check all
	// witnesses so the pairing is evidence-backed, not merely interval math.
	witnessStart := StartState{Sample: startLo, Index: i0}
	path, err := Replay(r, codes, State{Sample: startLo, Index: i0})
	if err != nil {
		return Trajectory{}, false
	}
	if err := VerifyWitnesses(path, witnesses); err != nil {
		return Trajectory{}, false
	}
	tr.Witness = witnessStart
	return tr, true
}

// preimageBand returns the interval of x such that clamp(x+c, A, B) lies in
// [bandLo, bandHi] (which is already contained in [A,B]).
func preimageBand(bandLo, bandHi, c, a, b int64) (preLo, preHi int64) {
	// clamp(z,A,B) >= bandLo:
	//   if bandLo > A then z >= bandLo, otherwise the lower output bound is
	//   automatically satisfied because clamp outputs are >= A.
	if bandLo > a {
		preLo = bandLo - c
	} else {
		preLo = negInf64
	}
	// clamp(z,A,B) <= bandHi:
	//   if bandHi < B then z <= bandHi, otherwise automatic.
	if bandHi < b {
		preHi = bandHi - c
	} else {
		preHi = posInf64
	}
	return preLo, preHi
}

// mergeSeamIntervals groups feasible trajectories by seam index and merges
// overlapping or adjacent integer seam intervals. Genuine gaps
// (next.lo > cur.hi+1) are preserved as separate SeamRange values.
func mergeSeamIntervals(trs []Trajectory) []SeamRange {
	byIndex := make(map[int][]Trajectory)
	var indexOrder []int
	for _, tr := range trs {
		if _, seen := byIndex[tr.SeamIndex]; !seen {
			indexOrder = append(indexOrder, tr.SeamIndex)
		}
		byIndex[tr.SeamIndex] = append(byIndex[tr.SeamIndex], tr)
	}
	sort.Ints(indexOrder)

	var ranges []SeamRange
	for _, idx := range indexOrder {
		group := byIndex[idx]
		// Sort by seam lo then wider hi first.
		sort.Slice(group, func(a, b int) bool {
			if group[a].SeamLo != group[b].SeamLo {
				return group[a].SeamLo < group[b].SeamLo
			}
			return group[a].SeamHi > group[b].SeamHi
		})

		curLo := group[0].SeamLo
		curHi := group[0].SeamHi
		curTr := group[0]
		flush := func() {
			ranges = append(ranges, SeamRange{
				Index:    idx,
				SampleLo: curLo,
				SampleHi: curHi,
				Witness:  curTr.Witness,
				Seam:     State{Sample: curTr.SeamLo, Index: idx},
				StartLo:  curTr.StartLo,
				StartHi:  curTr.StartHi,
			})
		}
		for _, tr := range group[1:] {
			if int64(tr.SeamLo) <= int64(curHi)+1 {
				// Overlapping or adjacent integer intervals: merge. The
				// representative witness stays the one from the first
				// constituent; WitnessForSeam covers every merged point.
				if tr.SeamHi > curHi {
					curHi = tr.SeamHi
				}
			} else {
				flush()
				curLo = tr.SeamLo
				curHi = tr.SeamHi
				curTr = tr
			}
		}
		flush()
	}
	return ranges
}
