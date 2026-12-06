package blockshrink

import (
	"fmt"
	"sort"
)

// NewPlan produces an executable shrink plan for req.
//
// It performs, in order:
//  1. input validation and grouping of identical physical runs (sharing);
//  2. the fixed-block-in-tail hard check (a clear reason even when there is
//     enough total space);
//  3. prefix capacity and fixed-barrier contiguous placement checks;
//  4. exact/deterministic packing of runs into the fixed-free prefix
//     segments;
//  5. construction of an ordered move sequence (copy + atomic switch per
//     step), using intermediate park hops when fragmentation blocks direct
//     placement; a bounded BFS fallback is used for tiny instances if the
//     constructive scheduler stalls.
//
// Every returned Step carries the exact source/destination ranges and the
// full set of mapping references switched atomically, plus the ranges
// reclaimed after its switch.
func NewPlan(req Request) (*Plan, error) {
	fixed, _, runs, err := normalize(req)
	if err != nil {
		return nil, err
	}

	P := BlockID(req.PrefixLength)
	N := BlockID(req.TotalBlocks)
	K := req.TransitBlocks

	// --- Hard check 1: pinned metadata must not live in the tail. --------
	var fixedTail []BlockID
	for _, fr := range fixed {
		for b := fr.Start; b < fr.End(); b++ {
			if b >= P {
				fixedTail = append(fixedTail, b)
			}
		}
	}
	sort.Slice(fixedTail, func(i, j int) bool { return fixedTail[i] < fixedTail[j] })
	if len(fixedTail) > 0 {
		return nil, &PlanError{
			Code:      ReasonFixedInTail,
			Message:   fmt.Sprintf("%d fixed metadata block(s) lie at or beyond prefix boundary P=%d; the tail [%d,%d) cannot be decommissioned while those blocks are pinned", len(fixedTail), P, P, N),
			FixedTail: fixedTail,
			Details: map[string]string{
				"prefix_length": fmt.Sprintf("%d", P),
				"total_blocks":  fmt.Sprintf("%d", N),
			},
		}
	}

	// --- Hard check 2: total prefix capacity. ----------------------------
	var fixedInPrefix int64
	for _, fr := range fixed {
		fixedInPrefix += int64(fr.Length) // all fixed are now known to be < P
	}
	var sumLen int64
	for _, r := range runs {
		sumLen += r.length
	}
	available := req.PrefixLength - fixedInPrefix
	if sumLen > available {
		return nil, &PlanError{
			Code:       ReasonInsufficientSpace,
			Message:    fmt.Sprintf("live runs need %d prefix blocks but only %d are available after %d fixed metadata block(s)", sumLen, available, fixedInPrefix),
			NeedBlocks: sumLen,
			HaveBlocks: available,
			Details: map[string]string{
				"prefix_length":  fmt.Sprintf("%d", req.PrefixLength),
				"fixed_blocks":   fmt.Sprintf("%d", fixedInPrefix),
				"run_blocks":     fmt.Sprintf("%d", sumLen),
				"transit_blocks": fmt.Sprintf("%d", K),
			},
		}
	}

	// --- Hard check 3: each run fits a fixed-free prefix segment. --------
	segs := prefixSegments(fixed, P)
	maxSeg := int64(0)
	for _, sg := range segs {
		if sg.Length > maxSeg {
			maxSeg = sg.Length
		}
	}
	for _, r := range runs {
		if r.length > maxSeg {
			return nil, &PlanError{
				Code:    ReasonRunTooLargeForPrefixSegment,
				Message: fmt.Sprintf("run %s is %d blocks long but the largest fixed-free prefix segment is %d blocks; it cannot be placed contiguously in the retained prefix", r.id, r.length, maxSeg),
				Details: map[string]string{
					"run":             string(r.id),
					"run_length":      fmt.Sprintf("%d", r.length),
					"largest_segment": fmt.Sprintf("%d", maxSeg),
				},
			}
		}
	}

	// --- Target packing into prefix segments. ----------------------------
	targets, ok := packTargets(runs, segs)
	if !ok {
		return nil, &PlanError{
			Code:    ReasonNoContiguousPlacement,
			Message: fmt.Sprintf("runs total %d blocks fit the prefix in aggregate but cannot be packed contiguously into the fixed-delimited segments %v", sumLen, segs),
			Details: map[string]string{
				"run_blocks":   fmt.Sprintf("%d", sumLen),
				"segments":     fmt.Sprintf("%v", segs),
				"fixed_ranges": fmt.Sprintf("%v", fixed),
			},
		}
	}

	plan := &Plan{
		Request:     req,
		Prefix:      BlockRange{Start: 0, Length: req.PrefixLength},
		Tail:        BlockRange{Start: P, Length: int64(N - P)},
		Transit:     BlockRange{Start: N, Length: K},
		FixedSorted: fixed,
	}
	for i, nr := range runs {
		plan.Runs = append(plan.Runs, RunInfo{
			ID:      nr.id,
			Length:  nr.length,
			Initial: nr.init,
			Final:   targets[i],
			Refs:    append([]MappingRef(nil), nr.refs...),
			Shared:  nr.shared,
		})
	}

	// --- Constructive schedule. ------------------------------------------
	sim := newSimulator(runs, targets, fixed, N+BlockID(K), P, K)
	steps, err := sim.scheduleConstructive()
	if err == nil {
		plan.Steps = steps
		plan.PlannerPath = "constructive"
		return plan, nil
	}

	// --- BFS fallback for tiny universes (deterministic completeness). ---
	UEnd := N + BlockID(K)
	if UEnd <= 24 && len(runs) <= 8 {
		moves, berr := bfsSequence(runs, fixed, P, UEnd)
		if berr == nil {
			sim2 := newSimulator(runs, targets, fixed, UEnd, P, K)
			steps2, merr := sim2.applyMoves(moves)
			if merr == nil {
				plan.Steps = steps2
				plan.PlannerPath = "bfs-fallback"
				for i := range plan.Runs {
					plan.Runs[i].Final = sim2.runs[i].cur
				}
				return plan, nil
			}
			err = merr
		}
		// BFS also found no sequence: keep the constructive diagnostic
		// (gap/run/transit numbers) as the returned reason.
		return nil, err
	}
	return nil, err
}

// packTargets assigns every run to one fixed-free prefix segment and returns
// the exact target range per run index. It first tries first-fit-decreasing
// (deterministic, fast), then an exact symmetry-pruned DFS for small inputs.
func packTargets(runs []*normRun, segs []BlockRange) ([]BlockRange, bool) {
	n := len(runs)
	if n == 0 {
		return nil, true
	}
	caps := make([]int64, len(segs))
	for j, sg := range segs {
		caps[j] = sg.Length
	}

	// Order run indices by descending length (tie: ascending index).
	order := make([]int, n)
	for i := range order {
		order[i] = i
	}
	sort.Slice(order, func(a, b int) bool {
		x, y := runs[order[a]], runs[order[b]]
		if x.length != y.length {
			return x.length > y.length
		}
		return order[a] < order[b]
	})

	// Fast path: first-fit decreasing.
	rem := append([]int64(nil), caps...)
	assign := make([]int, n)
	ffdOK := true
	for _, ri := range order {
		placed := false
		for j := range caps {
			if rem[j] >= runs[ri].length {
				assign[ri] = j
				rem[j] -= runs[ri].length
				placed = true
				break
			}
		}
		if !placed {
			ffdOK = false
			break
		}
	}
	if ffdOK {
		return layoutFromAssignment(runs, segs, assign), true
	}

	// Exact DFS with symmetry pruning. Segment order is kept as-is; we sort
	// candidates by remaining capacity descending inside the search.
	budget := 200000
	nodes := 0
	assign = make([]int, n)
	var dfs func(k int, rem []int64) bool
	dfs = func(k int, rem []int64) bool {
		nodes++
		if nodes > budget {
			return false
		}
		if k == n {
			return true
		}
		ri := order[k]
		L := runs[ri].length
		// Candidate segments sorted by remaining capacity desc.
		cand := make([]int, len(rem))
		for j := range cand {
			cand[j] = j
		}
		sort.Slice(cand, func(a, b int) bool { return rem[cand[a]] > rem[cand[b]] })
		seenRem := map[int64]bool{}
		for _, j := range cand {
			if rem[j] < L {
				continue
			}
			if seenRem[rem[j]] {
				continue // symmetric segment state
			}
			seenRem[rem[j]] = true
			assign[ri] = j
			rem[j] -= L
			if dfs(k+1, rem) {
				return true
			}
			rem[j] += L
		}
		return false
	}
	if dfs(0, append([]int64(nil), caps...)) {
		return layoutFromAssignment(runs, segs, assign), true
	}
	return nil, false
}

// layoutFromAssignment packs assigned runs consecutively from each segment's
// start, ordering runs by their original index for determinism.
func layoutFromAssignment(runs []*normRun, segs []BlockRange, assign []int) []BlockRange {
	targets := make([]BlockRange, len(runs))
	type placed struct {
		idx int
		len int64
	}
	bySeg := map[int][]placed{}
	for i, j := range assign {
		bySeg[j] = append(bySeg[j], placed{i, runs[i].length})
	}
	for j, list := range bySeg {
		sort.Slice(list, func(a, b int) bool { return list[a].idx < list[b].idx })
		cursor := segs[j].Start
		for _, p := range list {
			targets[p.idx] = BlockRange{Start: cursor, Length: p.len}
			cursor += BlockID(p.len)
		}
	}
	return targets
}

// simRun is the mutable simulation state of one run.
type simRun struct {
	nr        *normRun
	target    BlockRange
	cur       BlockRange
	parkCount int
}

// simulator replays the planning state transitions while emitting steps.
type simulator struct {
	runs          []*simRun
	free          *freeList
	steps         []Step
	universeEnd   BlockID
	prefixLength  BlockID
	transitBlocks int64
}

func newSimulator(runs []*normRun, targets []BlockRange, fixed []BlockRange, universeEnd, prefixLength BlockID, transitBlocks int64) *simulator {
	sr := make([]*simRun, len(runs))
	var occupied []BlockRange
	for i, nr := range runs {
		sr[i] = &simRun{nr: nr, target: targets[i], cur: nr.init}
		occupied = append(occupied, nr.init)
	}
	occupied = append(occupied, fixed...)
	gaps := complement(occupied, 0, universeEnd)
	return &simulator{
		runs:          sr,
		free:          newFreeList(gaps),
		universeEnd:   universeEnd,
		prefixLength:  prefixLength,
		transitBlocks: transitBlocks,
	}
}

func (s *simulator) allAtTarget() bool {
	for _, r := range s.runs {
		if r.cur != r.target {
			return false
		}
	}
	return true
}

// emitMove validates and records one relocation and advances the simulated
// layout to the post-commit state.
func (s *simulator) emitMove(r *simRun, dst BlockRange, kind, note string) error {
	if dst.Length != r.nr.length {
		return fmt.Errorf("destination length %d != run length %d", dst.Length, r.nr.length)
	}
	if !s.free.contains(dst) {
		return fmt.Errorf("destination %s for run %s is not fully free", dst, r.nr.id)
	}
	if r.cur.Overlaps(dst) {
		return fmt.Errorf("destination %s overlaps current source %s of run %s", dst, r.cur, r.nr.id)
	}
	refs := make([]MappingRef, len(r.nr.refs))
	copy(refs, r.nr.refs)
	step := Step{
		Index:   len(s.steps),
		RunID:   r.nr.id,
		Length:  r.nr.length,
		Src:     r.cur,
		Dst:     dst,
		Switch:  refs,
		Reclaim: []BlockRange{{Start: r.cur.Start, Length: r.cur.Length}},
		Kind:    kind,
		Note:    note,
	}
	// Copy reserves dst; commit releases src. The recorded simulation state
	// is the post-commit layout used by subsequent planning decisions.
	if err := s.free.allocate(dst); err != nil {
		return err
	}
	s.free.release(r.cur)
	r.cur = dst
	s.steps = append(s.steps, step)
	return nil
}

// choosePark selects the most obstructive unfinished run that has at least one
// legal contiguous destination.
func (s *simulator) choosePark() *simRun {
	var best *simRun
	bestScore := -1
	for _, r := range s.runs {
		if r.cur == r.target {
			continue
		}
		if _, ok := s.free.findSmallestFit(r.nr.length, s.prefixLength); !ok {
			continue
		}
		score := 0
		for _, o := range s.runs {
			if o == r {
				continue
			}
			if r.cur.Overlaps(o.target) {
				score++
			}
		}
		// Prefer larger runs and lower index as deterministic tie-breakers.
		score = score*100000 + int(r.nr.length)
		if best == nil || score > bestScore {
			best = r
			bestScore = score
		}
	}
	return best
}

func (s *simulator) noMoveError() error {
	var minRun int64 = 1 << 62
	for _, r := range s.runs {
		if r.cur != r.target && r.nr.length < minRun {
			minRun = r.nr.length
		}
	}
	return &PlanError{
		Code:    ReasonNoMoveSpace,
		Message: fmt.Sprintf("no legal contiguous destination for the remaining runs: largest free gap is %d block(s), smallest pending run is %d block(s); increase TransitBlocks or free/rearrange contiguous space", s.free.maxGap(), minRun),
		Details: map[string]string{
			"largest_free_gap": fmt.Sprintf("%d", s.free.maxGap()),
			"smallest_run":     fmt.Sprintf("%d", minRun),
			"transit_blocks":   fmt.Sprintf("%d", s.transitBlocks),
		},
	}
}

func (s *simulator) scheduleConstructive() ([]Step, error) {
	for iter := 0; iter < 8000; iter++ {
		if s.allAtTarget() {
			return s.steps, nil
		}
		moved := false
		for _, r := range s.runs {
			if r.cur == r.target {
				continue
			}
			if s.free.contains(r.target) {
				if err := s.emitMove(r, r.target, "final", "copy run to its assigned prefix slot and switch all references"); err != nil {
					return nil, err
				}
				moved = true
			}
		}
		if s.allAtTarget() {
			return s.steps, nil
		}
		if moved {
			continue
		}
		chosen := s.choosePark()
		if chosen == nil {
			return nil, s.noMoveError()
		}
		dst, ok := s.free.findSmallestFit(chosen.nr.length, s.prefixLength)
		if !ok {
			return nil, s.noMoveError()
		}
		chosen.parkCount++
		if chosen.parkCount > len(s.runs)+3 {
			return nil, &PlanError{
				Code:    ReasonNoMoveSpace,
				Message: "fragmentation dependency could not be broken with the available transit blocks; increase TransitBlocks",
				Details: map[string]string{"parked_run": string(chosen.nr.id)},
			}
		}
		if err := s.emitMove(chosen, dst, "park", "intermediate hop to consolidate a contiguous prefix slot"); err != nil {
			return nil, err
		}
	}
	return nil, &PlanError{Code: ReasonNoMoveSpace, Message: "constructive scheduler did not converge within iteration budget"}
}

func (s *simulator) applyMoves(moves []bfsMove) ([]Step, error) {
	for _, m := range moves {
		r := s.runs[m.run]
		if err := s.emitMove(r, BlockRange{Start: m.dst, Length: r.nr.length}, "bfs", "BFS-found relocation"); err != nil {
			return nil, err
		}
	}
	if !s.allWithinPrefix(s.prefixLength) {
		return nil, fmt.Errorf("BFS sequence ends outside prefix")
	}
	return s.steps, nil
}

func (s *simulator) allWithinPrefix(P BlockID) bool {
	for _, r := range s.runs {
		if r.cur.End() > P {
			return false
		}
	}
	return true
}

// bfsMove is one abstract relocation found by the fallback search.
type bfsMove struct {
	run int
	dst BlockID
}

// bfsSequence performs a bounded BFS over run placements on the discrete
// block universe [0, UEnd). It finds any state in which every run lies fully
// inside the retained prefix. The move rule matches the execution model: a
// run may only move to a contiguous range of currently free blocks (which
// excludes its own still-mapped source and all fixed blocks).
func bfsSequence(runs []*normRun, fixed []BlockRange, P, uEnd BlockID) ([]bfsMove, error) {
	n := len(runs)
	start := make([]BlockID, n)
	for i, r := range runs {
		start[i] = r.init.Start
	}
	fixedSet := map[BlockID]bool{}
	for _, fr := range fixed {
		for b := fr.Start; b < fr.End(); b++ {
			fixedSet[b] = true
		}
	}

	encode := func(pos []BlockID) string {
		b := make([]byte, 0, n*4)
		for _, p := range pos {
			v := uint64(p)
			for k := 0; k < 8; k++ {
				b = append(b, byte(v>>uint(8*k)))
			}
		}
		return string(b)
	}
	isGoal := func(pos []BlockID) bool {
		for i, p := range pos {
			if p+BlockID(runs[i].length) > P {
				return false
			}
		}
		return true
	}

	startKey := encode(start)
	parent := map[string]string{startKey: ""}
	action := map[string]bfsMove{}
	queue := [][]BlockID{append([]BlockID(nil), start...)}
	const stateBudget = 150000
	visited := 1

	for len(queue) > 0 {
		cur := queue[0]
		queue = queue[1:]
		key := encode(cur)
		if isGoal(cur) {
			var moves []bfsMove
			for key != startKey {
				mv, ok := action[key]
				if !ok {
					return nil, fmt.Errorf("BFS reconstruction failed")
				}
				moves = append(moves, mv)
				key = parent[key]
			}
			for i, j := 0, len(moves)-1; i < j; i, j = i+1, j-1 {
				moves[i], moves[j] = moves[j], moves[i]
			}
			return moves, nil
		}

		occupied := map[BlockID]int{}
		for i, p := range cur {
			for j := int64(0); j < runs[i].length; j++ {
				occupied[p+BlockID(j)] = i
			}
		}

		for i := 0; i < n; i++ {
			L := runs[i].length
			for d := BlockID(0); d+BlockID(L) <= uEnd; d++ {
				if d == cur[i] {
					continue
				}
				legal := true
				for j := int64(0); j < L; j++ {
					b := d + BlockID(j)
					if fixedSet[b] {
						legal = false
						break
					}
					if _, busy := occupied[b]; busy {
						legal = false
						break
					}
				}
				if !legal {
					continue
				}
				npos := append([]BlockID(nil), cur...)
				npos[i] = d
				nk := encode(npos)
				if _, seen := parent[nk]; seen {
					continue
				}
				parent[nk] = key
				action[nk] = bfsMove{run: i, dst: d}
				visited++
				if visited > stateBudget {
					return nil, &PlanError{Code: ReasonNoMoveSpace, Message: "BFS fallback exceeded state budget; instance too fragmented/large for exhaustive search"}
				}
				queue = append(queue, npos)
			}
		}
	}
	return nil, &PlanError{Code: ReasonNoMoveSpace, Message: "no legal relocation sequence reaches a layout with all runs inside the prefix; the available transit blocks are insufficient for the fragmentation"}
}
