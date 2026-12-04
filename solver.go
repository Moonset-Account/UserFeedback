package reconstruct

import "math"

// coefTerm is one linear coefficient of an offset cost on bit pos.
type coefTerm struct {
	pos  int
	coef float64
}

// touchEntry records that flipping bit pos changes oc[read][off] by coef.
type touchEntry struct {
	read int
	off  int
	coef float64
}

// preparedRead is the validated read with precomputed per-offset linear
// cost forms and feasible candidate offsets.
type preparedRead struct {
	bits    string
	weights []float64
	fixed   *int

	off     [3]int // offset value per table index k
	base    [3]float64
	coef    [3][]coefTerm
	matched [3]int
	trimmed [3]int

	// cand are the table indices k that may be chosen (successful alignments).
	cand []int
}

// preparedGroup is a validated parity constraint.
type preparedGroup struct {
	positions []int
	parity    int
	maxPos    int
}

// witness stores a complete assignment and its incremental leaf cost.
type witness struct {
	bits []int
	cost float64
}

// trackResult holds pass-1 minima and witnesses.
type trackResult struct {
	best     float64
	canon    *witness
	condBest [][2]float64
	condWit  [][2]*witness
}

// solver carries the mutable DFS state.
type solver struct {
	n           int
	tol         float64
	maxAll      int
	edge        [3]float64
	reads       []*preparedRead
	groups      []preparedGroup
	touch       [][]touchEntry
	oc          [][3]float64 // current per-read per-offset cost form value
	bits        []int
	gxor        []int
	groupsAtPos [][]int // group indices containing each position
	completedAt [][]int // group indices whose maximum position is each pos

	scratchOffset []int
}

// leafCost computes the total assignment cost at the current DFS leaf and the
// deterministic best offset index per read (smallest k on ties).
func (s *solver) leafCost() float64 {
	total := 0.0
	for i, r := range s.reads {
		best := math.Inf(1)
		bestK := -1
		for _, k := range r.cand { // ascending k => smallest offset wins ties
			v := s.oc[i][k]
			if v < best {
				best = v
				bestK = k
			}
		}
		if bestK >= 0 {
			total += best
			s.scratchOffset[i] = bestK
		} else {
			s.scratchOffset[i] = -1
		}
	}
	return total
}

// applyCostFlip updates the incremental offset costs when position pos is
// toggled from 0 to 1 (direction=+1) or from 1 to 0 (direction=-1).
func (s *solver) applyCostFlip(pos int, direction int) {
	deltaSign := float64(direction) // +1 for 0->1, -1 for 1->0
	for _, e := range s.touch[pos] {
		s.oc[e.read][e.off] += e.coef * deltaSign
	}
}

// flipParity updates maintained XOR state for groups containing pos.
// dir is +1 when assigning x_pos=1 and -1 when undoing it (XOR with 1 is
// its own inverse, so the same toggle works).
func (s *solver) flipParity(pos int) {
	for _, g := range s.groupsAtPos[pos] {
		s.gxor[g] ^= 1
	}
}

// parityCompleteOK reports whether all groups whose last assigned position is
// pos currently satisfy their check.
func (s *solver) parityCompleteOK(pos int) bool {
	for _, g := range s.completedAt[pos] {
		if s.gxor[g] != s.groups[g].parity {
			return false
		}
	}
	return true
}

// walk enumerates all parity-feasible assignments in lexicographic traversal
// order (position 0 is the outermost, value 0 explored first) and invokes hook
// at every leaf. Incremental cost/parity state is maintained and restored.
func (s *solver) walk(hook func(cost float64)) {
	// Reset mutable state for a fresh traversal.
	for i := range s.bits {
		s.bits[i] = 0
	}
	for g := range s.gxor {
		s.gxor[g] = 0
	}
	for i := range s.reads {
		for k := 0; k < 3; k++ {
			s.oc[i][k] = s.reads[i].base[k]
		}
	}

	var dfs func(pos int)
	dfs = func(pos int) {
		if pos == s.n {
			hook(s.leafCost())
			return
		}

		// Branch x[pos] = 0: state already has this value (unvisited
		// positions stay zero), and XOR contribution is zero. Groups whose
		// last position is pos are now complete and must be checked too.
		if s.parityCompleteOK(pos) {
			dfs(pos + 1)
		}

		// Branch x[pos] = 1.
		s.bits[pos] = 1
		s.flipParity(pos)
		if s.parityCompleteOK(pos) {
			s.applyCostFlip(pos, +1)
			dfs(pos + 1)
			s.applyCostFlip(pos, -1)
		}
		s.flipParity(pos) // undo XOR toggle
		s.bits[pos] = 0
	}
	dfs(0)
}

// runTrack performs pass 1 and records the global optimum and conditional
// best witnesses.
func (s *solver) runTrack() *trackResult {
	tr := &trackResult{
		best:     math.Inf(1),
		condBest: make([][2]float64, s.n),
		condWit:  make([][2]*witness, s.n),
	}
	for p := 0; p < s.n; p++ {
		tr.condBest[p][0] = math.Inf(1)
		tr.condBest[p][1] = math.Inf(1)
	}

	s.walk(func(cost float64) {
		if cost < tr.best {
			tr.best = cost
			tr.canon = &witness{bits: append([]int(nil), s.bits...), cost: cost}
		}
		for p := 0; p < s.n; p++ {
			b := s.bits[p]
			if cost < tr.condBest[p][b] {
				tr.condBest[p][b] = cost
				tr.condWit[p][b] = &witness{bits: append([]int(nil), s.bits...), cost: cost}
			}
		}
	})
	return tr
}

// runCollect performs pass 2: counts optimal assignments (within tol of
// best) and collects up to s.maxAll bit snapshots in lexicographic order.
func (s *solver) runCollect(best, tol float64) (int, [][]int) {
	count := 0
	var snapshots [][]int
	if s.maxAll < 0 {
		s.walk(func(cost float64) {
			if math.Abs(cost-best) <= tol {
				count++
			}
		})
		return count, nil
	}
	s.walk(func(cost float64) {
		if math.Abs(cost-best) > tol {
			return
		}
		count++
		if len(snapshots) < s.maxAll {
			snapshots = append(snapshots, append([]int(nil), s.bits...))
		}
	})
	return count, snapshots
}
