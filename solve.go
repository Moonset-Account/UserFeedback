package ringverify

import (
	"fmt"
	"math/bits"
)

// SolveOptions tunes the head-combination search.
type SolveOptions struct {
	// UnknownRobust, when true, requires every distinct-module/stop pair to
	// differ at at least two SELECTED heads. Then any one selected head
	// returning unknown (its position is marked) can never make two modules
	// look equal. The default (false) implements the literal selection
	// criterion of the task: one distinguishing head is enough; the Identify
	// entry falls back to a reread when a marked unknown erases the only
	// available distinction.
	UnknownRobust bool
}

// SolveResult is the outcome of SelectHeads.
type SolveResult struct {
	// Feasible is true when a separating head combination exists; then Plan
	// is non-nil. Otherwise Witness describes a genuinely indistinguishable
	// module pair and stop positions.
	Feasible bool
	// Plan is the minimum-cost tie-winning combination (Feasible only).
	Plan *Plan
	// Witness is the first deterministic collision found over all candidate
	// heads (infeasible only).
	Witness *Collision
	// CandidateHeads is the number of candidate read heads.
	CandidateHeads int
	// ConstraintCount is the number of cross-module/stop-pair constraints.
	ConstraintCount int
	// MinCost is the optimum total cost (Feasible only).
	MinCost int
	// Robust reports whether the unknown-robust criterion was requested.
	Robust bool
}

// Plan is a solved, installed head combination together with its library.
type Plan struct {
	lib      *Library
	robust   bool
	ranks    []int // sorted ranks (bit positions in the selection mask)
	mask     uint64
	cost     int
	selected []Head // in ascending Head.Index order
}

// SelectedHeads returns a copy of the selected heads in angle-sequence order.
func (p *Plan) SelectedHeads() []Head {
	out := make([]Head, len(p.selected))
	copy(out, p.selected)
	return out
}

// SelectedSequences returns the Head.Index values of the selected heads in
// angle-sequence order.
func (p *Plan) SelectedSequences() []int {
	out := make([]int, len(p.selected))
	for i, h := range p.selected {
		out[i] = h.Index
	}
	return out
}

// Mask is the internal uint64 selection mask over sorted candidate ranks.
func (p *Plan) Mask() uint64 { return p.mask }

// Cost is the total installation cost of the combination.
func (p *Plan) Cost() int { return p.cost }

// Robust reports whether the plan was built under the one-unknown-robust
// criterion.
func (p *Plan) Robust() bool { return p.robust }

// Tolerance is the stop-deviation tolerance in pitches used by the library.
func (p *Plan) Tolerance() int { return p.lib.tolerance }

// constraint is one cross-module hypothesis pair. diff is the mask of
// candidate-head ranks at which the two full readings differ.
type constraint struct {
	diff uint64
	mi   int
	mj   int
	di   int
	dj   int
}

// Solve selects the minimum-cost separating head combination with the
// default (full-reading) criterion and the angle-Index tie-break.
func (l *Library) Solve() (*SolveResult, error) {
	return l.SolveWithOptions(SolveOptions{})
}

// SolveWithOptions behaves like Solve but accepts solver options.
func (l *Library) SolveWithOptions(opt SolveOptions) (*SolveResult, error) {
	cs := l.constraints()
	need := 1
	if opt.UnknownRobust {
		need = 2
	}

	// A constraint whose diff mask contains fewer than `need` heads cannot be
	// satisfied by ANY subset of the candidates. For the default criterion
	// this is exactly diff == 0: the pair has identical readings even when
	// every installable head is used, so no combination can work.
	for _, c := range cs {
		if bits.OnesCount64(c.diff) < need {
			return &SolveResult{
				Feasible:        false,
				Witness:         l.buildCollision(c),
				CandidateHeads:  len(l.order),
				ConstraintCount: len(cs),
				Robust:          opt.UnknownRobust,
			}, nil
		}
	}

	mask, cost := l.search(cs, need)
	plan := l.newPlan(mask, cost, opt.UnknownRobust)
	return &SolveResult{
		Feasible:        true,
		Plan:            plan,
		MinCost:         cost,
		CandidateHeads:  len(l.order),
		ConstraintCount: len(cs),
		Robust:          opt.UnknownRobust,
	}, nil
}

func (l *Library) constraints() []constraint {
	var cs []constraint
	for mi := 0; mi < len(l.modules); mi++ {
		for mj := mi + 1; mj < len(l.modules); mj++ {
			for di := range l.deviations {
				for dj := range l.deviations {
					var diff uint64
					for rank := 0; rank < len(l.order); rank++ {
						if l.vec[mi][di][rank] != l.vec[mj][dj][rank] {
							diff |= uint64(1) << uint(rank)
						}
					}
					cs = append(cs, constraint{diff: diff, mi: mi, mj: mj, di: di, dj: dj})
				}
			}
		}
	}
	return cs
}

func (l *Library) buildCollision(c constraint) *Collision {
	da := l.deviations[c.di]
	db := l.deviations[c.dj]
	readA := append([]Bit(nil), l.vec[c.mi][c.di]...)
	readB := append([]Bit(nil), l.vec[c.mj][c.dj]...)

	// RingLevel: do the two complete N-cell markers match at these deviations
	// when sampled at every grid slot (not just the candidate angles)?
	ringLevel := true
	markA := l.modules[c.mi].Mark
	markB := l.modules[c.mj].Mark
	for pos := 0; pos < l.N; pos++ {
		if markA[normalizeIndex(pos+da, l.N)] != markB[normalizeIndex(pos+db, l.N)] {
			ringLevel = false
			break
		}
	}

	return &Collision{
		ModuleA:   l.modules[c.mi].ID,
		ModuleB:   l.modules[c.mj].ID,
		DevA:      da,
		DevB:      db,
		ReadA:     readA,
		ReadB:     readB,
		DiffMask:  c.diff,
		RingLevel: ringLevel,
	}
}

func (l *Library) newPlan(mask uint64, cost int, robust bool) *Plan {
	k := len(l.order)
	ranks := make([]int, 0, bits.OnesCount64(mask))
	selected := make([]Head, 0, bits.OnesCount64(mask))
	for rank := 0; rank < k; rank++ {
		if mask&(uint64(1)<<uint(rank)) != 0 {
			ranks = append(ranks, rank)
			selected = append(selected, l.heads[l.order[rank]])
		}
	}
	return &Plan{lib: l, robust: robust, ranks: ranks, mask: mask, cost: cost, selected: selected}
}

func allRankMask(k int) uint64 {
	if k >= MaxHeads {
		return ^uint64(0)
	}
	return (uint64(1) << uint(k)) - 1
}

// lexIndexLess compares two selection masks by the sorted ascending lists of
// set rank indices. Standard lexicographic order is used, so a list that is a
// proper prefix of the other is smaller. Rank order follows ascending
// Head.Index, i.e. the angle sequence number.
func lexIndexLess(a, b uint64, k int) bool {
	ia, ib := 0, 0
	for {
		for ia < k && a&(uint64(1)<<uint(ia)) == 0 {
			ia++
		}
		for ib < k && b&(uint64(1)<<uint(ib)) == 0 {
			ib++
		}
		if ia >= k || ib >= k {
			return ia >= k && ib < k
		}
		if ia != ib {
			return ia < ib
		}
		ia++
		ib++
	}
}

// search is an exact branch-and-bound DFS over the include/exclude decisions
// of heads in ascending Index order. It enumerates every subset that can
// still satisfy the coverage requirements and can beat the incumbent cost;
// the comparator applies the cost minimum and the Index-list tie-break.
func (l *Library) search(cs []constraint, need int) (uint64, int) {
	k := len(l.order)
	costs := make([]int, k)
	totalCost := 0
	for rank, hi := range l.order {
		costs[rank] = l.heads[hi].Cost
		totalCost += costs[rank]
	}

	bestMask := allRankMask(k) // all heads is feasible after the caller's check
	bestCost := totalCost

	// A greedy feasible cover gives a tight initial cost upper bound. The DFS
	// below remains the exact optimizer.
	if gm, gc, ok := l.greedyCover(cs, need, costs); ok {
		if gc < bestCost || (gc == bestCost && lexIndexLess(gm, bestMask, k)) {
			bestMask, bestCost = gm, gc
		}
	}

	var dfs func(i int, mask uint64, cost int)
	dfs = func(i int, mask uint64, cost int) {
		if cost > bestCost {
			return
		}

		// Undecided ranks are [i, k). A constraint that still needs `need`
		// selected heads inside its diff mask cannot be satisfied if the
		// remaining ranks do not contain enough of them.
		var remaining uint64
		if i < k {
			remaining = allRankMask(k) &^ ((uint64(1) << uint(i)) - 1)
		}
		for _, c := range cs {
			have := bits.OnesCount64(mask & c.diff)
			if have >= need {
				continue
			}
			canAdd := bits.OnesCount64(c.diff & remaining)
			if have+canAdd < need {
				return
			}
		}

		if i == k {
			if cost < bestCost || (cost == bestCost && lexIndexLess(mask, bestMask, k)) {
				bestMask, bestCost = mask, cost
			}
			return
		}

		bit := uint64(1) << uint(i)
		// Include first: this reaches good (and lex-early) solutions quickly.
		newCost := cost + costs[i]
		if newCost <= bestCost {
			dfs(i+1, mask|bit, newCost)
		}
		dfs(i+1, mask, cost)
	}
	dfs(0, 0, 0)

	return bestMask, bestCost
}

// greedyCover builds a feasible cover (each constraint covered at least
// `need` times) by repeatedly adding the head that most reduces the total
// coverage deficit; ties prefer lower cost then lower rank.
func (l *Library) greedyCover(cs []constraint, need int, costs []int) (uint64, int, bool) {
	k := len(costs)
	var mask uint64
	cost := 0
	for {
		satisfied := true
		for _, c := range cs {
			if bits.OnesCount64(mask&c.diff) < need {
				satisfied = false
				break
			}
		}
		if satisfied {
			return mask, cost, true
		}

		bestRank := -1
		bestScore := 0
		bestCost := 0
		for r := 0; r < k; r++ {
			if mask&(uint64(1)<<uint(r)) != 0 {
				continue
			}
			score := 0
			for _, c := range cs {
				have := bits.OnesCount64(mask & c.diff)
				if have >= need {
					continue
				}
				if c.diff&(uint64(1)<<uint(r)) != 0 {
					score += need - have
				}
			}
			if score == 0 {
				continue
			}
			if bestRank == -1 || score > bestScore ||
				(score == bestScore && (costs[r] < bestCost ||
					(costs[r] == bestCost && r < bestRank))) {
				bestRank = r
				bestScore = score
				bestCost = costs[r]
			}
		}
		if bestRank == -1 {
			return 0, 0, false
		}
		mask |= uint64(1) << uint(bestRank)
		cost += costs[bestRank]
	}
}

// String renders the result summary, useful in logs and README examples.
func (r *SolveResult) String() string {
	if r.Feasible {
		return fmt.Sprintf("feasible: selected %d heads %v with cost %d (%d constraints)",
			len(r.Plan.SelectedSequences()), r.Plan.SelectedSequences(), r.MinCost, r.ConstraintCount)
	}
	return "infeasible: " + r.Witness.Describe()
}
