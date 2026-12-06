package framesched

import (
	"sort"
	"strings"
	"time"
)

// SolveStats exposes deterministic search counters for diagnostics and tests.
type SolveStats struct {
	// LengthsTried is the number of frame lengths handed to the CSP.
	LengthsTried int
	// CSPNodes counts station-assignment search nodes.
	CSPNodes int64
	// PatternsConsidered counts station patterns offered to the outer search.
	PatternsConsidered int64
	// MemoHits counts reused known-infeasible mask states.
	MemoHits int64
	// Duration is wall-clock time spent in Solve.
	Duration time.Duration
}

// StationSchedule is the per-station result: the slot-by-slot direction grid
// and the actual cyclic service-interval statistics.
type StationSchedule struct {
	ID  string
	Dir []Direction // length Solution.FrameLen; Dir[t] is slot t

	CountUplink   int
	CountDownlink int
	CountIdle     int

	// MaxServiceGap is the actual maximum cyclic distance between consecutive
	// service slots (the requested "实际最大服务间隔").
	MaxServiceGap int
	// MaxIdleRun is the actual longest cyclic run of silent slots.
	MaxIdleRun int
}

// Solution is the shortest feasible frame found within Problem.MaxFrameLen.
type Solution struct {
	// FrameLen is the shortest feasible period L found.
	FrameLen int
	// LowerBound is the proven per-station lower bound the search started at.
	LowerBound int
	// Stations follows Problem.Stations order.
	Stations []StationSchedule
	// ByID maps station id to its schedule (pointers alias Stations entries).
	ByID map[string]*StationSchedule

	// LengthsTried lists every frame length searched, ascending, including
	// the successful FrameLen as its last entry.
	LengthsTried []int
	Stats        SolveStats
}

// DirectionAt returns the direction of station id at slot t.
func (s *Solution) DirectionAt(stationID string, slot int) (Direction, bool) {
	st, ok := s.ByID[stationID]
	if !ok || slot < 0 || slot >= len(st.Dir) {
		return Idle, false
	}
	return st.Dir[slot], true
}

type runStats struct {
	cspNodes           int64
	patternsConsidered int64
	memoHits           int64
}

// Solve finds the shortest feasible frame length L in
// [lowerBound(p), p.MaxFrameLen] and returns the full cyclic slot plan.
//
// The search is complete for the modelled constraints: for each candidate L
// every station's feasible cyclic patterns are enumerated (with all local
// requirements), and a backtracking CSP chooses one pattern per station while
// propagating the adjacency rule as per-slot direction masks. Lengths are
// tested ascending, so the first success is the shortest feasible period.
func Solve(p Problem) (*Solution, error) {
	if err := ValidateProblem(p); err != nil {
		return nil, err
	}

	lb := lowerBound(p)
	order := buildStationOrder(p)
	started := time.Now()
	stats := &runStats{}

	tried := make([]int, 0)
	var lastDiag string

	for L := lb; L <= p.MaxFrameLen; L++ {
		tried = append(tried, L)
		sol, ok := solveLength(p, L, order, stats)
		if ok {
			sol.LowerBound = lb
			sol.LengthsTried = append([]int(nil), tried...)
			sol.Stats = SolveStats{
				LengthsTried:       len(tried),
				CSPNodes:           stats.cspNodes,
				PatternsConsidered: stats.patternsConsidered,
				MemoHits:           stats.memoHits,
				Duration:           time.Since(started),
			}
			return sol, nil
		}
		lastDiag = "no joint pattern assignment"
	}

	err := &NoSolutionError{
		MaxFrameLen: p.MaxFrameLen,
		LowerBound:  lb,
		Tried:       tried,
	}
	if len(tried) == 0 {
		err.Reasons = []string{"MaxFrameLen is below the proven lower bound " + itoa(lb)}
	} else {
		err.Reasons = []string{lastDiag + " for every tried length"}
	}
	return nil, err
}

// buildStationOrder chooses the station assignment order: anchored stations
// first (their phase is pinned), then higher adjacency degree, then tighter
// per-station requirements, then id for determinism.
func buildStationOrder(p Problem) []int {
	n := len(p.Stations)
	degree := make([]int, n)
	index := make(map[string]int, n)
	for i := range p.Stations {
		index[p.Stations[i].ID] = i
	}
	for _, e := range p.Edges {
		degree[index[e.A]]++
		degree[index[e.B]]++
	}
	order := make([]int, n)
	for i := range order {
		order[i] = i
	}
	sort.SliceStable(order, func(i, j int) bool {
		a, b := order[i], order[j]
		sa, sb := p.Stations[a], p.Stations[b]
		aa, ab := sa.Anchor != nil, sb.Anchor != nil
		if aa != ab {
			return aa
		}
		if degree[a] != degree[b] {
			return degree[a] > degree[b]
		}
		needA := sa.MinUplink + sa.MinDownlink + 2*sa.GuardSlots
		needB := sb.MinUplink + sb.MinDownlink + 2*sb.GuardSlots
		if needA != needB {
			return needA > needB
		}
		if sa.MaxServiceGap != sb.MaxServiceGap {
			return sa.MaxServiceGap < sb.MaxServiceGap
		}
		return sa.ID < sb.ID
	})
	return order
}

func solveLength(p Problem, L int, order []int, stats *runStats) (*Solution, bool) {
	n := len(p.Stations)

	// Initial per-slot allowed-direction masks: everything allowed except the
	// anchor pin (applied as a single-direction mask at its absolute slot).
	base := make([][]slotMask, n)
	for i := range p.Stations {
		m := make([]slotMask, L)
		for t := 0; t < L; t++ {
			m[t] = maskAll
		}
		if a := p.Stations[i].Anchor; a != nil && a.Slot < L {
			m[a.Slot] = directionBit(a.Dir)
		}
		base[i] = m
	}

	failed := make(map[string]bool)
	chosen := make([]Pattern, 0, n)
	var result *Solution

	var search func(k int, masks [][]slotMask) bool
	search = func(k int, masks [][]slotMask) bool {
		stats.cspNodes++

		if k == n {
			sol := buildSolution(p, L, order, chosen)
			if verr := VerifySolution(p, sol); verr != nil {
				// The enumerator guarantees per-station validity and masks
				// guarantee adjacency/anchors; reaching here means a library
				// bug rather than an infeasible instance.
				return false
			}
			result = sol
			return true
		}

		key := masksKey(order, k, masks)
		if failed[key] {
			stats.memoHits++
			return false
		}

		// Forward checking: every unassigned station must retain at least
		// one pattern under the masks accumulated so far.
		for q := k; q < n; q++ {
			j := order[q]
			if !hasPattern(L, p.Stations[j], masks[j]) {
				failed[key] = true
				return false
			}
		}

		idx := order[k]
		found := enumeratePatterns(L, p.Stations[idx], masks[idx], func(pat Pattern) bool {
			stats.patternsConsidered++
			chosen = append(chosen, pat)

			next := cloneMasks(masks)
			for q := k + 1; q < n; q++ {
				j := order[q]
				for t := 0; t < L; t++ {
					next[j][t] &= projectionMask(pat.Dir[t])
				}
			}

			if search(k+1, next) {
				return true
			}
			chosen = chosen[:len(chosen)-1]
			return false
		})
		if found {
			// A nested assignment succeeded; result was captured at the leaf.
			return true
		}

		failed[key] = true
		return false
	}

	if search(0, base) {
		return result, true
	}
	return nil, false
}

func buildSolution(p Problem, L int, order []int, chosen []Pattern) *Solution {
	sol := &Solution{
		FrameLen: L,
		Stations: make([]StationSchedule, len(p.Stations)),
		ByID:     make(map[string]*StationSchedule, len(p.Stations)),
	}
	for k, pat := range chosen {
		idx := order[k]
		spec := p.Stations[idx]
		ss := StationSchedule{
			ID:            spec.ID,
			Dir:           append([]Direction(nil), pat.Dir...),
			CountUplink:   pat.CountUplink,
			CountDownlink: pat.CountDownlink,
			CountIdle:     pat.CountIdle,
			MaxServiceGap: pat.MaxServiceGap,
			MaxIdleRun:    pat.MaxIdleRun,
		}
		sol.Stations[idx] = ss
		sol.ByID[spec.ID] = &sol.Stations[idx]
	}
	return sol
}

func cloneMasks(in [][]slotMask) [][]slotMask {
	out := make([][]slotMask, len(in))
	for i := range in {
		out[i] = append([]slotMask(nil), in[i]...)
	}
	return out
}

// masksKey serializes the masks of stations order[k:] (the unassigned ones).
// All vectors have the same length L, so concatenation is unambiguous.
func masksKey(order []int, k int, masks [][]slotMask) string {
	var b strings.Builder
	for q := k; q < len(order); q++ {
		m := masks[order[q]]
		b.Grow(len(m))
		for _, v := range m {
			b.WriteByte(byte(v))
		}
	}
	return b.String()
}
