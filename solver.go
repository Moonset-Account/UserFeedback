package wom

import (
	"sort"
	"strconv"
	"strings"
)

// solver performs the exact backward search.
//
// A round is feasible for a set of entry states X when the solver can label
// states with round symbols so that:
//   - every entry state has a legal, within-budget zero-to-one write y for
//     every symbol of the round;
//   - each y carries one label only, hence the decoder is a function of the
//     current bits and the round number;
//   - every resulting state y belongs to a feasible entry set of the next
//     round (the last round has no remaining requirement).
//
// The search is recursive and purely functional from the caller's point of
// view: failed branches roll back every label and write they added, and
// feasibility of exactly R rounds is probed from the initial state. The
// maximal guaranteed count is the largest feasible prefix; feasibility is
// prefix-closed because a table for R rounds can always be truncated.
type solver struct {
	n *normalized

	candCache map[uint64][]uint16
	failed    map[string]bool

	label  []map[uint16]string
	policy []map[uint16]map[string]Write
}

type job struct {
	x      uint16
	symbol string
	idx    int
}

func newSolver(n *normalized) *solver {
	return &solver{
		n:         n,
		candCache: make(map[uint64][]uint16),
		failed:    make(map[string]bool),
	}
}

func (s *solver) solve() Solution {
	totalRounds := len(s.n.symbols)

	// Probe each requested prefix length. Keep the tables of the largest
	// feasible one.
	var bestLabel []map[uint16]string
	var bestPolicy []map[uint16]map[string]Write
	guaranteed := 0

	for R := 1; R <= totalRounds; R++ {
		// The failed-memo is horizon-specific: feasibility of (round, entry
		// set) depends on how many rounds remain, so it must not carry over
		// between probes of different prefix lengths.
		s.failed = make(map[string]bool)
		s.label = make([]map[uint16]string, R)
		s.policy = make([]map[uint16]map[string]Write, R)
		for r := 0; r < R; r++ {
			s.label[r] = map[uint16]string{}
			s.policy[r] = map[uint16]map[string]Write{}
		}
		if !s.feasible(0, []uint16{s.n.bad1}, R) {
			return s.buildSolution(bestLabel, bestPolicy, guaranteed, true)
		}
		guaranteed = R
		bestLabel = cloneLabels(s.label)
		bestPolicy = clonePoliciesState(s.policy)
	}
	return s.buildSolution(bestLabel, bestPolicy, guaranteed, false)
}

func cloneLabels(in []map[uint16]string) []map[uint16]string {
	out := make([]map[uint16]string, len(in))
	for r, m := range in {
		out[r] = make(map[uint16]string, len(m))
		for k, v := range m {
			out[r][k] = v
		}
	}
	return out
}

func clonePoliciesState(in []map[uint16]map[string]Write) []map[uint16]map[string]Write {
	out := make([]map[uint16]map[string]Write, len(in))
	for r, m := range in {
		out[r] = make(map[uint16]map[string]Write, len(m))
		for x, row := range m {
			nr := make(map[string]Write, len(row))
			for sym, w := range row {
				nr[sym] = w
			}
			out[r][x] = nr
		}
	}
	return out
}

func (s *solver) buildSolution(
	label []map[uint16]string,
	policy []map[uint16]map[string]Write,
	R int,
	infeasible bool,
) Solution {
	out := Solution{
		GuaranteedRounds: R,
		InitialState:     s.n.bad1,
		Tables:           make([]RoundTable, 0, R),
	}
	for r := 0; r < R; r++ {
		t := RoundTable{
			Round:  r,
			Flips:  s.n.flips[r],
			Policy: make(map[uint16]map[string]Write, len(policy[r])),
			Decode: make(map[uint16]string, len(label[r])),
		}
		xs := make([]uint16, 0, len(policy[r]))
		for x := range policy[r] {
			xs = append(xs, x)
		}
		sort.Slice(xs, func(i, j int) bool { return xs[i] < xs[j] })
		for _, x := range xs {
			rowIn := policy[r][x]
			rowOut := make(map[string]Write, len(rowIn))
			for sym, w := range rowIn {
				rowOut[sym] = w
			}
			t.Policy[x] = rowOut
		}
		ys := make([]uint16, 0, len(label[r]))
		for y := range label[r] {
			ys = append(ys, y)
		}
		sort.Slice(ys, func(i, j int) bool { return ys[i] < ys[j] })
		for _, y := range ys {
			t.Decode[y] = label[r][y]
		}
		out.Tables = append(out.Tables, t)
	}
	if infeasible {
		out.NextRoundInfeasible = true
		out.InfeasibleRound = R
	}
	return out
}

func memoKey(r int, xs []uint16) string {
	var b strings.Builder
	b.WriteString(strconv.Itoa(r))
	b.WriteByte(':')
	for _, x := range xs {
		b.WriteString(strconv.FormatUint(uint64(x), 16))
		b.WriteByte(',')
	}
	return b.String()
}

// feasible reports whether rounds r..R-1 can be guaranteed when round r may
// be entered through exactly the states in xs. On success it leaves a
// complete labeling/policy for those rounds in the working maps; on failure
// it restores the working maps to their state on entry, so a failed deeper
// probe can never corrupt tables already accepted by an outer round.
func (s *solver) feasible(r int, xs []uint16, R int) bool {
	if len(xs) == 0 {
		return false
	}
	key := memoKey(r, xs)
	if s.failed[key] {
		return false
	}
	snapLabel := cloneLabels(s.label)
	snapPolicy := clonePoliciesState(s.policy)

	jobs := make([]job, 0, len(xs)*len(s.n.symbols[r]))
	for _, x := range xs {
		for idx, sym := range s.n.symbols[r] {
			jobs = append(jobs, job{x: x, symbol: sym, idx: idx})
		}
	}
	// Most constrained first: entry states with the fewest legal targets.
	sort.SliceStable(jobs, func(i, j int) bool {
		ci := s.candidates(r, jobs[i].x)
		cj := s.candidates(r, jobs[j].x)
		if len(ci) != len(cj) {
			return len(ci) < len(cj)
		}
		if jobs[i].x != jobs[j].x {
			return jobs[i].x < jobs[j].x
		}
		return jobs[i].idx < jobs[j].idx
	})
	ok := s.assign(r, xs, jobs, 0, R)
	if !ok {
		s.label = snapLabel
		s.policy = snapPolicy
		s.failed[key] = true
	}
	return ok
}

func (s *solver) assign(r int, xs []uint16, jobs []job, ji, R int) bool {
	if ji == len(jobs) {
		return s.nextRoundFeasible(r, xs, R)
	}
	j := jobs[ji]
	cands := s.candidates(r, j.x)
	for _, y := range cands {
		existing, taken := s.label[r][y]
		if taken && existing != j.symbol {
			continue
		}
		var addedLabel bool
		if !taken {
			s.label[r][y] = j.symbol
			addedLabel = true
		}
		w := Write{From: j.x, Symbol: j.symbol, Next: y, Flips: popCount(y &^ j.x)}
		row, exists := s.policy[r][j.x]
		var addedRow bool
		if !exists {
			row = map[string]Write{}
			s.policy[r][j.x] = row
			addedRow = true
		}
		prev, had := row[j.symbol]
		row[j.symbol] = w

		if s.assign(r, xs, jobs, ji+1, R) {
			return true
		}

		if had {
			row[j.symbol] = prev
		} else {
			delete(row, j.symbol)
		}
		if addedRow {
			delete(s.policy[r], j.x)
		}
		if addedLabel {
			delete(s.label[r], y)
		}
	}
	return false
}

// nextRoundFeasible collects every state the completed round r can produce
// and asks whether the remaining rounds are feasible from that exact set.
func (s *solver) nextRoundFeasible(r int, xs []uint16, R int) bool {
	if r == R-1 {
		return true
	}
	produced := map[uint16]bool{}
	for _, x := range xs {
		for _, w := range s.policy[r][x] {
			produced[w.Next] = true
		}
	}
	out := make([]uint16, 0, len(produced))
	for y := range produced {
		out = append(out, y)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return s.feasible(r+1, out, R)
}

// candidates returns every legal target state reachable from x within the
// round's flip budget, ordered deterministically (fewest set bits first).
func (s *solver) candidates(r int, x uint16) []uint16 {
	key := uint64(x)<<32 | uint64(uint32(r))
	if c, ok := s.candCache[key]; ok {
		return c
	}
	k := s.n.flips[r]
	free := s.n.mask &^ (s.n.bad0 | x)
	var out []uint16
	for sub := free; ; sub = (sub - 1) & free {
		if popCount(sub) <= k {
			out = append(out, x|sub)
		}
		if sub == 0 {
			break
		}
	}
	sort.Slice(out, func(i, j int) bool {
		ci, cj := popCount(out[i]), popCount(out[j])
		if ci != cj {
			return ci < cj
		}
		return out[i] < out[j]
	})
	s.candCache[key] = out
	return out
}
