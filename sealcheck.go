// Package sealcheck verifies whether character arcs left by a circular seal
// on the edges of different vouchers can belong to the same stamped seam.
//
// # Domain model
//
// A circular seal carries N finite graduations with a fixed template
// character order. One stamping has a single rotation value, which must be
// one of a finite set of allowed graduations. Each voucher edge carries one
// arc: a run of consecutive seal slots, some possibly missing. Every
// observed character carries its own measured angle and its own allowed
// angular error; an arc may have a known reading direction or require both
// directions to be tried.
//
// Two arcs belong to the two sides of one seam exactly when a common
// rotation exists under which both arcs match the template within their
// per-character tolerances, and their covered template positions are
// complementary: mutually disjoint, jointly covering the whole circle, with
// touching endpoints.
package sealcheck

import (
	"fmt"
	"math"
	"sort"
	"strconv"
	"strings"
)

// Missing marks a gap slot on an arc. The slot still occupies a seal
// graduation (so it contributes to arc coverage) but imposes no character
// constraint.
const Missing rune = 0

// Template defines the circular seal.
type Template struct {
	// Order is the template character sequence in increasing (forward)
	// order around the circle; its length N is the graduation count.
	Order []rune
	// Graduations are the only allowed stamping rotation values, in the
	// same angular unit as the observed angles (typically degrees).
	Graduations []float64
	// Step is the angular pitch between adjacent template graduations.
	Step float64
}

// ObservedChar is one slot of an arc.
type ObservedChar struct {
	Rune      rune
	Angle     float64 // measured absolute angle on the voucher edge
	Tolerance float64 // per-character allowed angular error, must be >= 0
}

// Arc is a character arc left on one voucher edge. Its slots occupy
// consecutive seal graduations. When DirectionKnown is false both reading
// directions are tried.
type Arc struct {
	ID             string
	Slots          []ObservedChar
	DirectionKnown bool
	Forward        bool // used only when DirectionKnown is true
}

// Placement is one concrete feasible placement of an arc on the seal.
type Placement struct {
	ArcID    string
	Rotation float64 // chosen allowed graduation
	Reversed bool    // true means backward reading direction
	Anchor   int     // template position covered by Slots[0]
	Covered  []int   // sorted template positions covered by this placement
}

// PairPlacement witnesses that two arcs fit one shared stamping rotation.
type PairPlacement struct {
	Rotation float64
	A        Placement
	B        Placement
}

// Pairing is one matched pair inside a full-group arrangement.
type Pairing struct {
	ID1, ID2 string
	Rotation float64
}

// Solution is one full-group arrangement: every voucher is paired, each pair
// shares one rotation and the two sides are complementary.
type Solution struct {
	Pairs []Pairing
}

// PairReport describes one unordered pair of arcs.
type PairReport struct {
	ID1, ID2 string
	// Compatible reports whether this pair alone can fit one stamping.
	Compatible bool
	Feasible   []PairPlacement
	// InSomeSolution is true when the pair occurs in at least one full
	// perfect arrangement of all vouchers.
	InSomeSolution bool
	// InAllSolutions is true when every full arrangement contains the pair
	// (only meaningful when the whole group is solvable).
	InAllSolutions bool
	// Example holds a full-group arrangement containing this pair and is
	// populated for disputed pairs.
	Example *Solution
}

// Report is the complete verification result.
type Report struct {
	Pairs         []PairReport
	Solutions     []Solution
	GroupSolvable bool
	// DisputedPairs lists "id1|id2" keys of pairs that occur in some but
	// not all full arrangements.
	DisputedPairs []string
}

func mod(n, m int) int {
	r := n % m
	if r < 0 {
		r += m
	}
	return r
}

// angleDiff returns the shortest signed-equivalent distance from b to a on a
// circle of circumference c, wrapped into [-c/2, c/2].
func angleDiff(a, b, c float64) float64 {
	d := math.Mod(a-b, c)
	if d > c/2 {
		d -= c
	} else if d < -c/2 {
		d += c
	}
	return d
}

func validate(t Template, arcs []Arc) error {
	n := len(t.Order)
	if n < 2 {
		return fmt.Errorf("template must define at least 2 graduations, got %d", n)
	}
	if t.Step <= 0 {
		return fmt.Errorf("step must be positive, got %v", t.Step)
	}
	if len(t.Graduations) == 0 {
		return fmt.Errorf("at least one allowed graduation is required")
	}
	seenGrad := map[float64]bool{}
	for _, g := range t.Graduations {
		if math.IsNaN(g) || math.IsInf(g, 0) {
			return fmt.Errorf("graduation values must be finite")
		}
		if seenGrad[g] {
			return fmt.Errorf("duplicate graduation %v", g)
		}
		seenGrad[g] = true
	}
	for i, r := range t.Order {
		if r == Missing {
			return fmt.Errorf("template position %d uses the missing marker", i)
		}
	}
	ids := map[string]bool{}
	for i, a := range arcs {
		if a.ID == "" {
			return fmt.Errorf("arc %d has an empty ID", i)
		}
		if ids[a.ID] {
			return fmt.Errorf("duplicate arc ID %q", a.ID)
		}
		ids[a.ID] = true
		if len(a.Slots) == 0 {
			return fmt.Errorf("arc %q has no slots", a.ID)
		}
		if len(a.Slots) > n {
			return fmt.Errorf("arc %q has %d slots but the seal has only %d graduations", a.ID, len(a.Slots), n)
		}
		for k, s := range a.Slots {
			if s.Tolerance < 0 {
				return fmt.Errorf("arc %q slot %d has negative tolerance %v", a.ID, k, s.Tolerance)
			}
			if math.IsNaN(s.Angle) || math.IsInf(s.Angle, 0) {
				return fmt.Errorf("arc %q slot %d has a non-finite angle", a.ID, k)
			}
			if math.IsNaN(s.Tolerance) || math.IsInf(s.Tolerance, 0) {
				return fmt.Errorf("arc %q slot %d has a non-finite tolerance", a.ID, k)
			}
		}
	}
	return nil
}

// feasiblePlacements enumerates every distinct placement of the arc that
// matches the template under an allowed rotation. Equivalent placements
// (same rotation, direction and covered graduations, reachable from several
// anchor values when an arc wraps around) are reported once.
func feasiblePlacements(t Template, a Arc) []Placement {
	n := len(t.Order)
	circ := float64(n) * t.Step
	var directions []bool
	if a.DirectionKnown {
		directions = []bool{a.Forward}
	} else {
		directions = []bool{true, false}
	}
	var out []Placement
	seen := map[string]bool{}
	for _, rot := range t.Graduations {
		for _, forward := range directions {
			for anchor := 0; anchor < n; anchor++ {
				ok := true
				covered := make([]int, len(a.Slots))
				for k, s := range a.Slots {
					var pos int
					if forward {
						pos = mod(anchor+k, n)
					} else {
						pos = mod(anchor-k, n)
					}
					// The predicted angle is the absolute template angle of
					// the graduation this slot lands on.
					predicted := rot + float64(pos)*t.Step
					if math.Abs(angleDiff(s.Angle, predicted, circ)) > s.Tolerance {
						ok = false
						break
					}
					if s.Rune != Missing && s.Rune != t.Order[pos] {
						ok = false
						break
					}
					covered[k] = pos
				}
				if !ok {
					continue
				}
				sort.Ints(covered)
				covParts := make([]string, len(covered))
				for i, p := range covered {
					covParts[i] = strconv.Itoa(p)
				}
				key := strconv.FormatFloat(rot, 'g', -1, 64) + "|" +
					strconv.FormatBool(!forward) + "|" + strings.Join(covParts, ",")
				if seen[key] {
					continue
				}
				seen[key] = true
				out = append(out, Placement{
					ArcID:    a.ID,
					Rotation: rot,
					Reversed: !forward,
					Anchor:   anchor,
					Covered:  covered,
				})
			}
		}
	}
	return out
}

// isComplementary reports whether two covered-position sets are mutually
// disjoint, jointly cover every graduation exactly once and form two
// contiguous arcs with touching endpoints.
func isComplementary(n int, covA, covB []int) bool {
	mask := make([]int, n) // 0 free, 1 A, 2 B
	for _, p := range covA {
		if mask[p] != 0 {
			return false
		}
		mask[p] = 1
	}
	for _, p := range covB {
		if mask[p] != 0 {
			return false
		}
		mask[p] = 2
	}
	for _, v := range mask {
		if v == 0 {
			return false // union does not cover the whole circle
		}
	}
	// Each side must be one cyclic contiguous block, which is equivalent to
	// exactly two membership transitions around the circle.
	transitions := 0
	for i := 0; i < n; i++ {
		if mask[i] != mask[mod(i+1, n)] {
			transitions++
		}
	}
	return transitions == 2
}

func pairKey(a, b string) string {
	if a > b {
		a, b = b, a
	}
	return a + "|" + b
}

// Solve runs the full alignment verification.
func Solve(t Template, arcs []Arc) (*Report, error) {
	if err := validate(t, arcs); err != nil {
		return nil, err
	}
	n := len(t.Order)

	placements := make(map[string][]Placement, len(arcs))
	for _, a := range arcs {
		placements[a.ID] = feasiblePlacements(t, a)
	}

	// Index pair compatibility: unordered pair -> feasible shared placements.
	type edge struct{ i, j int }
	feasible := map[edge][]PairPlacement{}
	compat := map[edge]bool{}

	for i := 0; i < len(arcs); i++ {
		for j := i + 1; j < len(arcs); j++ {
			pa, pb := placements[arcs[i].ID], placements[arcs[j].ID]
			var fits []PairPlacement
			for _, x := range pa {
				for _, y := range pb {
					if x.Rotation != y.Rotation {
						continue
					}
					if !isComplementary(n, x.Covered, y.Covered) {
						continue
					}
					fits = append(fits, PairPlacement{Rotation: x.Rotation, A: x, B: y})
				}
			}
			if len(fits) > 0 {
				e := edge{i, j}
				compat[e] = true
				feasible[e] = fits
			}
		}
	}

	// Enumerate every distinct perfect matching of the compatibility graph.
	var solutions []Solution
	seenMatchings := map[string]bool{}
	used := make([]bool, len(arcs))
	var current []Pairing
	var enumerate func()
	enumerate = func() {
		first := -1
		for i := range arcs {
			if !used[i] {
				first = i
				break
			}
		}
		if first == -1 {
			cp := make([]Pairing, len(current))
			copy(cp, current)
			sort.Slice(cp, func(a, b int) bool { return cp[a].ID1 < cp[b].ID1 })
			keys := make([]string, len(cp))
			for i, p := range cp {
				keys[i] = pairKey(p.ID1, p.ID2)
			}
			sig := strings.Join(keys, ";")
			if seenMatchings[sig] {
				return
			}
			seenMatchings[sig] = true
			solutions = append(solutions, Solution{Pairs: cp})
			return
		}
		for j := first + 1; j < len(arcs); j++ {
			if used[j] {
				continue
			}
			e := edge{first, j}
			if !compat[e] {
				continue
			}
			used[first], used[j] = true, true
			current = append(current, Pairing{
				ID1: arcs[first].ID,
				ID2: arcs[j].ID,
				// Graduation order is deterministic; take the first witness.
				Rotation: feasible[e][0].Rotation,
			})
			enumerate()
			current = current[:len(current)-1]
			used[first], used[j] = false, false
		}
	}
	if len(arcs)%2 == 0 {
		enumerate()
	}

	solCount := map[string]int{}
	solExample := map[string]int{}
	for si, sol := range solutions {
		for _, p := range sol.Pairs {
			k := pairKey(p.ID1, p.ID2)
			solCount[k]++
			if _, ok := solExample[k]; !ok {
				solExample[k] = si
			}
		}
	}

	rep := &Report{
		Solutions:     solutions,
		GroupSolvable: len(solutions) > 0,
	}
	for i := 0; i < len(arcs); i++ {
		for j := i + 1; j < len(arcs); j++ {
			e := edge{i, j}
			pr := PairReport{ID1: arcs[i].ID, ID2: arcs[j].ID}
			if compat[e] {
				pr.Compatible = true
				pr.Feasible = feasible[e]
			}
			k := pairKey(pr.ID1, pr.ID2)
			if c := solCount[k]; c > 0 {
				pr.InSomeSolution = true
				if c == len(solutions) {
					pr.InAllSolutions = true
				} else {
					ex := solutions[solExample[k]]
					pr.Example = &ex
					rep.DisputedPairs = append(rep.DisputedPairs, k)
				}
			}
			rep.Pairs = append(rep.Pairs, pr)
		}
	}
	sort.Strings(rep.DisputedPairs)
	return rep, nil
}
