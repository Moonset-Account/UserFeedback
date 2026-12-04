package secalloc

import "fmt"

// Solve finds an arrangement of a short trace that lexicographically first
// maximizes the number of honored requests and then minimizes the total
// number of bytes written to zero (allocation wipes plus successful
// background zero requests).  Allocations may be placed at any start offset,
// including one chosen to make the aligned erase hull fit; when no placement
// is clear of live buffers the allocation is left unplaced and counted as a
// failure.
//
// The search is exhaustive over start offsets and is bounded by
// Config.MaxSearchNodes.  If the bound is hit before the optimum is proven,
// Solve returns ErrSearchBudget rather than a possibly sub-optimal plan.
func Solve(cfg Config, reqs []Request) (*Plan, *Run, error) {
	c, err := cfg.normalized()
	if err != nil {
		return nil, nil, err
	}
	if err := validateTrace(reqs); err != nil {
		return nil, nil, err
	}
	if len(reqs) == 0 {
		run, err := execute(c, reqs, []int{})
		if err != nil {
			return nil, nil, err
		}
		return &Plan{config: c, requests: []Request{}, starts: []int{}}, run, nil
	}

	s := &solver{
		cfg:        c,
		reqs:       append([]Request(nil), reqs...),
		starts:     make([]int, len(reqs)),
		bestSucc:   -1,
		bestZeros:  0,
		bestStarts: make([]int, len(reqs)),
		budget:     c.MaxSearchNodes,
	}
	for i := range s.starts {
		s.starts[i] = -1
	}
	s.greedySeed()
	if err := s.dfs(newState(c), 0, 0, 0); err != nil {
		return nil, nil, err
	}

	run, err := execute(c, s.reqs, s.bestStarts)
	if err != nil {
		return nil, nil, err
	}
	if run.Successes != s.bestSucc || run.ZeroBytes != s.bestZeros {
		return nil, nil, fmt.Errorf(
			"secalloc: internal inconsistency: search found %d successes / %d zero bytes, replay produced %d / %d",
			s.bestSucc, s.bestZeros, run.Successes, run.ZeroBytes)
	}
	plan := &Plan{config: c, requests: s.reqs, starts: append([]int(nil), s.bestStarts...)}
	return plan, run, nil
}

type solver struct {
	cfg        Config
	reqs       []Request
	starts     []int
	bestSucc   int
	bestZeros  int
	bestStarts []int
	budget     int
	nodes      int
}

// record keeps the better of the incumbent and (succ, zeros).
func (s *solver) record(succ, zeros int) {
	if succ > s.bestSucc || (succ == s.bestSucc && zeros < s.bestZeros) {
		s.bestSucc = succ
		s.bestZeros = zeros
		copy(s.bestStarts, s.starts)
	}
}

// greedySeed replays the trace choosing, per allocation, the feasible start
// with the smallest immediate wipe (ties broken by the lowest start).  It only
// supplies a starting incumbent for the exact search.
func (s *solver) greedySeed() {
	st := newState(s.cfg)
	succ, zeros := 0, 0
	for i, req := range s.reqs {
		start := -1
		if req.Kind == OpAlloc {
			start = cheapestStart(st, req)
		}
		next := cloneState(st)
		act, err := apply(next, req, start)
		if err != nil {
			s.starts[i] = -1
			continue
		}
		s.starts[i] = start
		st = next
		succ++
		zeros += act.zeroBytes()
	}
	s.record(succ, zeros)
}

func cheapestStart(st *state, req Request) int {
	bestStart, bestWipe := -1, 0
	for _, cand := range candidateStarts(st, req) {
		act, err := apply(cloneState(st), req, cand)
		if err != nil {
			continue
		}
		if bestStart < 0 || act.EraseLen < bestWipe {
			bestStart, bestWipe = cand, act.EraseLen
		}
	}
	return bestStart
}

// dfs explores the subtree that begins at request i.  st is owned by this
// call and must not be mutated.
func (s *solver) dfs(st *state, i, succ, zeros int) error {
	s.nodes++
	if s.nodes > s.budget {
		return ErrSearchBudget
	}
	if i == len(s.reqs) {
		s.record(succ, zeros)
		return nil
	}
	remaining := len(s.reqs) - i
	if succ+remaining < s.bestSucc {
		return nil
	}
	if succ+remaining == s.bestSucc && zeros+s.remainingZeroRequests(i) > s.bestZeros {
		// Matching the incumbent's success count forces every remaining
		// background zero request; their lengths are an admissible lower
		// bound on this subtree's zero total.
		return nil
	}

	req := s.reqs[i]
	if req.Kind != OpAlloc {
		next := cloneState(st)
		act, err := apply(next, req, -1)
		s.starts[i] = -1
		if err != nil {
			return s.dfs(next, i+1, succ, zeros)
		}
		return s.dfs(next, i+1, succ+1, zeros+act.zeroBytes())
	}

	for _, cand := range candidateStarts(st, req) {
		next := cloneState(st)
		act, err := apply(next, req, cand)
		if err != nil {
			continue
		}
		s.starts[i] = cand
		if err := s.dfs(next, i+1, succ+1, zeros+act.zeroBytes()); err != nil {
			s.starts[i] = -1
			return err
		}
	}
	// Deliberately leave this allocation unplaced.
	s.starts[i] = -1
	next := cloneState(st)
	return s.dfs(next, i+1, succ, zeros)
}

// remainingZeroRequests sums the lengths of background zero requests at or
// after index i.
func (s *solver) remainingZeroRequests(i int) int {
	n := 0
	for _, r := range s.reqs[i:] {
		if r.Kind == OpZero && r.Length > 0 {
			n += r.Length
		}
	}
	return n
}
