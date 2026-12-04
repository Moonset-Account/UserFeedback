// Package reconstruct implements exact forensic reconstruction of a small
// (at most 20 original bits) sealed-medium fragment from repeated sector
// reads that may each carry one shared one-bit alignment deviation, together
// with overlapping device-written grouped parity checks.
//
// # Model
//
// Let the original fragment be x[0..N-1], N <= 20. Every read i supplies an
// observed zero/one string r_i[0..L_i-1] and a non-negative trust weight
// w_i[j] for each observed bit. A read uses exactly one alignment deviation
// d in {-1, 0, +1}, shared by all of its bits. Under offset d the observed
// bit r_i[j] aligns to original position p = j + d. Observed bits whose
// p falls outside [0, N) are edge bits and are truncated ("cut off"); they
// never contribute mismatch cost. An offset with no matched bit at all is an
// unsuccessful alignment: for a free read that offset is not a candidate,
// and for a read whose offset is pinned by the input the whole read is
// unused (only successfully aligned reads contribute evidence).
//
// Choosing offset d for read i costs the input-given edge handling cost
// EdgeCosts[d] (table order: -1, 0, +1), once per read, plus the weighted
// mismatch sum over matched pairs:
//
//	cost_i(x, d) = EdgeCosts[d] + sum_{matched j} w_i[j] * [x[j+d] != r_i[j]]
//
// Each ParityGroup is a hard device-written constraint
// XOR_{p in Positions} x[p] = Parity; coverage ranges of different groups
// may overlap.
//
// Reconstruct searches every parity-satisfying assignment x (exact
// enumeration of 2^N with incremental cost maintenance and parity pruning),
// scores each x with the best (minimum-cost) offset per read, and reports the
// minimum total cost C*. A position is determined when every optimal
// assignment agrees on it; otherwise it is Unknown. For every unknown
// position the result carries a complete optimal-cost explanation in which
// that bit takes the opposite value of the canonical explanation (the
// "equivalent evidence" of ambiguity).
package reconstruct

import (
	"errors"
	"fmt"
	"math"
)

// Offset values for the three possible one-bit alignment deviations.
const (
	OffsetMinusOne = -1
	OffsetZero     = 0
	OffsetPlusOne  = 1
)

// Bit is one original fragment bit, or Unknown when no value is determined
// across all minimum-cost explanations.
type Bit int

const (
	// BitZero is the determined value 0.
	BitZero Bit = 0
	// BitOne is the determined value 1.
	BitOne Bit = 1
	// Unknown marks a position that takes both values among optimal
	// explanations (or whose equivalence is within CostTolerance).
	Unknown Bit = -1
)

// Read is one repeated sector read.
type Read struct {
	// Bits is the observed zero/one string, e.g. "01101". It must be
	// non-empty and contain only '0' and '1'.
	Bits string

	// Weights has exactly len(Bits) entries. Each weight must be finite and
	// non-negative. A zero weight means that observed bit carries no trust.
	Weights []float64

	// Offset optionally pins the single shared alignment deviation of this
	// read to one of OffsetMinusOne, OffsetZero or OffsetPlusOne. When nil
	// the solver chooses the minimum-cost successful offset among the three.
	Offset *int
}

// ParityGroup is one device-written grouped parity check. The XOR of the
// original bits at Positions must equal Parity (0 = even parity, 1 = odd).
// Groups may cover overlapping position sets.
type ParityGroup struct {
	// Positions are original fragment indices in [0, N). Duplicates are
	// interpreted according to XOR semantics.
	Positions []int

	// Parity is the stored check bit, 0 or 1.
	Parity int
}

// Config configures a reconstruction run.
type Config struct {
	// N is the number of original fragment bits. It must be in [1, 20].
	N int

	// Reads are the repeated reads of the fragment. May be empty (parity-only
	// reconstruction).
	Reads []Read

	// Parity are the overlapping grouped parity constraints.
	Parity []ParityGroup

	// EdgeCosts gives the edge-handling cost of the three offsets in order
	// [-1, 0, +1], i.e. EdgeCosts[0] for OffsetMinusOne, EdgeCosts[1] for
	// OffsetZero and EdgeCosts[2] for OffsetPlusOne. Values must be finite
	// and non-negative.
	EdgeCosts [3]float64

	// CostTolerance is the absolute cost tolerance used to decide that two
	// costs are equivalent and to classify a bit as unknown. A value <= 0
	// selects the default 1e-9.
	CostTolerance float64

	// MaxAllOptimal bounds how many complete optimal explanations are
	// collected into Result.AllOptimal. A value of 0 selects the default
	// 128; a negative value disables collection of AllOptimal.
	MaxAllOptimal int
}

// AlignmentChoice records the resolved alignment of one read in an
// Explanation.
type AlignmentChoice struct {
	// Offset is the chosen alignment deviation (-1, 0 or +1).
	Offset int

	// Aligned is false when the read was pinned to an offset whose mapping
	// has no overlap with the fragment; such a read is not used and its
	// cost contribution is zero.
	Aligned bool

	// Matched is the number of observed bits mapped inside the fragment.
	Matched int

	// Trimmed is the number of observed edge bits cut off (len(Bits)-Matched
	// for a successful alignment).
	Trimmed int

	// MismatchCost is the weighted mismatch over matched bits.
	MismatchCost float64

	// EdgeCost is the input-given edge cost for Offset.
	EdgeCost float64

	// TotalCost is MismatchCost + EdgeCost for a used read, or 0 for an
	// unsuccessful pinned alignment.
	TotalCost float64
}

// Explanation is one complete reconstruction hypothesis: the full original
// bit assignment plus the resolved alignment of every read and its cost.
type Explanation struct {
	// Bits is the complete length-N original assignment (all entries 0/1).
	Bits []Bit

	// Cost is the total weighted mismatch plus edge-handling costs.
	Cost float64

	// Alignments has one entry per input Read, in input order.
	Alignments []AlignmentChoice

	// SatisfiesParity reports whether all parity groups hold for Bits.
	SatisfiesParity bool
}

// UnknownEvidence is the equal-cost opposite-value witness for one ambiguous
// position.
type UnknownEvidence struct {
	// Position is the ambiguous original index.
	Position int

	// CanonicalValue is the value at Position in Result.Canonical.
	CanonicalValue Bit

	// OppositeValue is 1-CanonicalValue.
	OppositeValue Bit

	// Explanation is a complete minimum-cost explanation whose bit at
	// Position equals OppositeValue. Its Cost equals Result.OptimalCost up
	// to CostTolerance (and exactly for integer-valued inputs).
	Explanation Explanation
}

// Result is the output of Reconstruct.
type Result struct {
	// Status[p] is BitZero/BitOne when every optimal explanation agrees on
	// position p, or Unknown when both values are available at equivalent
	// minimum cost.
	Status []Bit

	// Canonical is the lexicographically smallest complete optimal
	// explanation (positions ordered 0..N-1, value 0 preferred first).
	Canonical Explanation

	// Explanations is a deduplicated representative set of complete optimal
	// explanations: Canonical first, followed by one opposite-value witness
	// per unknown position. Distinct UnknownEvidence entries may share the
	// same Explanation; the slice dedups by bit assignment.
	Explanations []Explanation

	// UnknownEvidence holds, for every unknown position in ascending index
	// order, the equivalent opposite-value evidence.
	UnknownEvidence []UnknownEvidence

	// AllOptimal contains every optimal complete assignment (with
	// deterministic smallest-offset tie breaking per read) when
	// OptimalCount <= MaxAllOptimal; otherwise it is nil.
	AllOptimal []Explanation

	// OptimalCount is the number of optimal complete bit assignments
	// satisfying all parity constraints. Each assignment is scored with the
	// cheapest successful offset per read.
	OptimalCount int

	// OptimalCost is the minimum total cost C*.
	OptimalCost float64
}

// Sentinel errors. Errors wrapping these are returned by Reconstruct.
var (
	// ErrInvalidConfig is returned when the input configuration is malformed.
	ErrInvalidConfig = errors.New("reconstruct: invalid configuration")

	// ErrNoFeasible is returned when the parity constraints admit no
	// assignment at all.
	ErrNoFeasible = errors.New("reconstruct: parity constraints are unsatisfiable")
)

const defaultCostTolerance = 1e-9
const defaultMaxAllOptimal = 128

// OffsetRef returns a pointer to d, convenient for Read.Offset.
func OffsetRef(d int) *int { return &d }

// UniformWeights returns n identical trust weights.
func UniformWeights(n int, w float64) []float64 {
	ws := make([]float64, n)
	for i := range ws {
		ws[i] = w
	}
	return ws
}

// RangeParity builds a parity group covering the inclusive contiguous range
// [start, end] with the given stored parity bit. start must be <= end;
// validation against Config.N happens in Reconstruct.
func RangeParity(start, end, parity int) ParityGroup {
	ps := make([]int, 0, end-start+1)
	for p := start; p <= end; p++ {
		ps = append(ps, p)
	}
	return ParityGroup{Positions: ps, Parity: parity}
}

// validateAndPrepare checks the configuration and builds the internal solver.
func validateAndPrepare(cfg Config) (*solver, error) {
	if cfg.N < 1 || cfg.N > 20 {
		return nil, fmt.Errorf("%w: N=%d must be in [1,20]", ErrInvalidConfig, cfg.N)
	}
	if cfg.CostTolerance < 0 || math.IsNaN(cfg.CostTolerance) {
		return nil, fmt.Errorf("%w: CostTolerance must be finite and non-negative", ErrInvalidConfig)
	}
	tol := cfg.CostTolerance
	if tol == 0 {
		tol = defaultCostTolerance
	}
	maxAll := cfg.MaxAllOptimal
	if maxAll == 0 {
		maxAll = defaultMaxAllOptimal
	}
	for k, c := range cfg.EdgeCosts {
		if math.IsNaN(c) || math.IsInf(c, 0) || c < 0 {
			return nil, fmt.Errorf("%w: EdgeCosts[%d]=%v must be finite and non-negative", ErrInvalidConfig, k, c)
		}
	}

	s := &solver{
		n:             cfg.N,
		tol:           tol,
		maxAll:        maxAll,
		edge:          cfg.EdgeCosts,
		reads:         make([]*preparedRead, 0, len(cfg.Reads)),
		groups:        make([]preparedGroup, 0, len(cfg.Parity)),
		touch:         make([][]touchEntry, cfg.N),
		groupsAtPos:   make([][]int, cfg.N),
		completedAt:   make([][]int, cfg.N),
		oc:            make([][3]float64, len(cfg.Reads)),
		bits:          make([]int, cfg.N),
		gxor:          make([]int, len(cfg.Parity)),
		scratchOffset: make([]int, len(cfg.Reads)),
	}

	for i, r := range cfg.Reads {
		if r.Bits == "" {
			return nil, fmt.Errorf("%w: read %d has empty Bits", ErrInvalidConfig, i)
		}
		if len(r.Weights) != len(r.Bits) {
			return nil, fmt.Errorf("%w: read %d has %d weights for %d observed bits",
				ErrInvalidConfig, i, len(r.Weights), len(r.Bits))
		}
		for j, ch := range r.Bits {
			if ch != '0' && ch != '1' {
				return nil, fmt.Errorf("%w: read %d bit %d is %q, want '0' or '1'",
					ErrInvalidConfig, i, j, ch)
			}
			w := r.Weights[j]
			if math.IsNaN(w) || math.IsInf(w, 0) || w < 0 {
				return nil, fmt.Errorf("%w: read %d weight %d=%v must be finite and non-negative",
					ErrInvalidConfig, i, j, w)
			}
		}
		pr := &preparedRead{
			bits:    r.Bits,
			weights: append([]float64(nil), r.Weights...),
			fixed:   r.Offset,
		}
		if r.Offset != nil {
			switch *r.Offset {
			case OffsetMinusOne, OffsetZero, OffsetPlusOne:
			default:
				return nil, fmt.Errorf("%w: read %d Offset=%d must be -1, 0 or +1",
					ErrInvalidConfig, i, *r.Offset)
			}
		}
		// Build the three offset forms. Offset table index k:
		// k=0 -> d=-1, k=1 -> d=0, k=2 -> d=+1.
		for k, d := range offsetValues {
			pr.off[k] = d
			base := cfg.EdgeCosts[k] // cost at x=0 includes the offset edge charge
			matched := 0
			for j := 0; j < len(r.Bits); j++ {
				p := j + d
				if p < 0 || p >= cfg.N {
					continue // edge bit truncated
				}
				matched++
				w := r.Weights[j]
				if r.Bits[j] == '1' {
					// mismatch w*(1 - x_p): base +w, coefficient -w on x_p.
					base += w
					pr.coef[k] = append(pr.coef[k], coefTerm{pos: p, coef: -w})
					s.touch[p] = append(s.touch[p], touchEntry{read: i, off: k, coef: -w})
				} else {
					// mismatch w*x_p: coefficient +w on x_p.
					pr.coef[k] = append(pr.coef[k], coefTerm{pos: p, coef: w})
					s.touch[p] = append(s.touch[p], touchEntry{read: i, off: k, coef: w})
				}
			}
			pr.base[k] = base
			pr.matched[k] = matched
			pr.trimmed[k] = len(r.Bits) - matched
		}
		if r.Offset != nil {
			k := offsetIndex[*r.Offset]
			if pr.matched[k] > 0 {
				pr.cand = []int{k}
			} else {
				pr.cand = nil // unsuccessful pinned alignment: read unused
			}
		} else {
			for k := 0; k < 3; k++ {
				if pr.matched[k] > 0 {
					pr.cand = append(pr.cand, k)
				}
			}
		}
		// Initial incremental offset costs correspond to the all-zero assignment.
		for k := 0; k < 3; k++ {
			s.oc[i][k] = pr.base[k]
		}
		s.reads = append(s.reads, pr)
	}

	for g, pg := range cfg.Parity {
		if pg.Parity != 0 && pg.Parity != 1 {
			return nil, fmt.Errorf("%w: parity group %d Parity=%d must be 0 or 1",
				ErrInvalidConfig, g, pg.Parity)
		}
		if len(pg.Positions) == 0 {
			if pg.Parity == 1 {
				// Empty XOR is 0, so an odd empty group is impossible.
				return nil, ErrNoFeasible
			}
			// Empty even group is a no-op; keep slice index aligned with
			// cfg.Parity so gxor indexing stays consistent.
			s.groups = append(s.groups, preparedGroup{positions: nil, parity: 0, maxPos: -1})
			continue
		}
		pp := make([]int, len(pg.Positions))
		maxPos := -1
		for j, p := range pg.Positions {
			if p < 0 || p >= cfg.N {
				return nil, fmt.Errorf("%w: parity group %d position %d outside [0,%d)",
					ErrInvalidConfig, g, p, cfg.N)
			}
			pp[j] = p
			if p > maxPos {
				maxPos = p
			}
		}
		s.groups = append(s.groups, preparedGroup{positions: pp, parity: pg.Parity, maxPos: maxPos})
		for _, p := range pp {
			s.groupsAtPos[p] = append(s.groupsAtPos[p], g)
		}
		s.completedAt[maxPos] = append(s.completedAt[maxPos], g)
	}
	return s, nil
}

// offsetValues maps table index k to the alignment deviation.
var offsetValues = [3]int{OffsetMinusOne, OffsetZero, OffsetPlusOne}

var offsetIndex = map[int]int{OffsetMinusOne: 0, OffsetZero: 1, OffsetPlusOne: 2}

// evaluateExplanation computes the detailed, from-scratch cost and alignment
// choices for a complete bit assignment. It is the authoritative cost
// presentation used in returned Explanations.
func evaluateExplanation(cfg Config, bits []int) Explanation {
	ex := Explanation{
		Bits:       make([]Bit, len(bits)),
		Alignments: make([]AlignmentChoice, len(cfg.Reads)),
	}
	for p, b := range bits {
		ex.Bits[p] = Bit(b)
	}
	total := 0.0
	for i, r := range cfg.Reads {
		choice := AlignmentChoice{}
		var cand []int
		if r.Offset != nil {
			k := offsetIndex[*r.Offset]
			if countMatched(r, cfg.N, offsetValues[k]) == 0 {
				choice.Offset = *r.Offset
				choice.Aligned = false
				choice.Matched = 0
				choice.Trimmed = len(r.Bits)
				ex.Alignments[i] = choice
				continue
			}
			cand = []int{k}
		} else {
			for k := 0; k < 3; k++ {
				if countMatched(r, cfg.N, offsetValues[k]) > 0 {
					cand = append(cand, k)
				}
			}
		}

		bestK := -1
		bestTotal := math.Inf(1)
		var bestMismatch float64
		bestMatched, bestTrimmed := 0, 0
		for _, k := range cand {
			d := offsetValues[k]
			mismatch := 0.0
			matched := 0
			for j := 0; j < len(r.Bits); j++ {
				p := j + d
				if p < 0 || p >= cfg.N {
					continue
				}
				matched++
				if bits[p] != int(r.Bits[j]-'0') {
					mismatch += r.Weights[j]
				}
			}
			edge := cfg.EdgeCosts[k]
			tc := mismatch + edge
			// Strict comparison with ascending k keeps the smallest offset
			// on exact ties, matching the incremental solver.
			if tc < bestTotal {
				bestTotal = tc
				bestK = k
				bestMismatch = mismatch
				bestMatched = matched
				bestTrimmed = len(r.Bits) - matched
			}
		}
		if bestK < 0 {
			// No successful candidate (cannot happen for free reads because
			// d=0 always overlaps a non-empty read and N>=1).
			ex.Alignments[i] = AlignmentChoice{Aligned: false, Trimmed: len(r.Bits)}
			continue
		}
		choice.Offset = offsetValues[bestK]
		choice.Aligned = true
		choice.Matched = bestMatched
		choice.Trimmed = bestTrimmed
		choice.MismatchCost = bestMismatch
		choice.EdgeCost = cfg.EdgeCosts[bestK]
		choice.TotalCost = bestTotal
		ex.Alignments[i] = choice
		total += bestTotal
	}
	ex.Cost = total
	ex.SatisfiesParity = satisfiesParity(cfg.Parity, bits)
	return ex
}

func countMatched(r Read, n, d int) int {
	m := 0
	for j := 0; j < len(r.Bits); j++ {
		p := j + d
		if p >= 0 && p < n {
			m++
		}
	}
	return m
}

func satisfiesParity(groups []ParityGroup, bits []int) bool {
	for _, g := range groups {
		x := 0
		for _, p := range g.Positions {
			x ^= bits[p]
		}
		if x != g.Parity {
			return false
		}
	}
	return true
}

// Reconstruct runs the exact reconstruction and returns the determined bits,
// the canonical optimal explanation, the representative opposite-value
// evidence for every unknown bit, and (for small optimal sets) every optimal
// explanation.
//
// It returns an error wrapping ErrInvalidConfig for malformed input and an
// error wrapping ErrNoFeasible when the parity constraints are unsatisfiable.
func Reconstruct(cfg Config) (*Result, error) {
	s, err := validateAndPrepare(cfg)
	if err != nil {
		return nil, err
	}

	// Pass 1: exact incremental DFS over all parity-feasible assignments,
	// tracking the global optimum and per-(position,value) conditional bests.
	track := s.runTrack()
	if track.best == math.Inf(1) {
		return nil, ErrNoFeasible
	}

	canonBits := append([]int(nil), track.canon.bits...)
	canonEx := evaluateExplanation(cfg, canonBits)
	bestCost := canonEx.Cost

	res := &Result{
		Status:          make([]Bit, cfg.N),
		Canonical:       canonEx,
		Explanations:    []Explanation{canonEx},
		UnknownEvidence: []UnknownEvidence{},
		OptimalCount:    0,
		OptimalCost:     bestCost,
	}

	seenKey := map[string]bool{bitKey(canonBits): true}
	canonVal := func(p int) int { return canonBits[p] }

	for p := 0; p < cfg.N; p++ {
		c0 := track.condBest[p][0]
		c1 := track.condBest[p][1]
		forceZero := c1 > track.best+s.tol
		forceOne := c0 > track.best+s.tol
		switch {
		case forceZero && !forceOne:
			res.Status[p] = BitZero
		case forceOne && !forceZero:
			res.Status[p] = BitOne
		default:
			res.Status[p] = Unknown
			opp := 1 - canonVal(p)
			wit := track.condWit[p][opp]
			if wit == nil {
				return nil, fmt.Errorf("%w: internal: no witness for unknown position %d", ErrNoFeasible, p)
			}
			wbits := append([]int(nil), wit.bits...)
			ev := evaluateExplanation(cfg, wbits)
			ue := UnknownEvidence{
				Position:       p,
				CanonicalValue: Bit(canonVal(p)),
				OppositeValue:  Bit(opp),
				Explanation:    ev,
			}
			res.UnknownEvidence = append(res.UnknownEvidence, ue)
			key := bitKey(wbits)
			if !seenKey[key] {
				seenKey[key] = true
				res.Explanations = append(res.Explanations, ev)
			}
		}
	}

	// Pass 2: count all optimal assignments and optionally collect them.
	count, snapshots := s.runCollect(track.best, s.tol)
	res.OptimalCount = count
	if count <= s.maxAll && s.maxAll >= 0 {
		res.AllOptimal = make([]Explanation, 0, len(snapshots))
		for _, snap := range snapshots {
			res.AllOptimal = append(res.AllOptimal, evaluateExplanation(cfg, snap))
		}
	}
	return res, nil
}

func bitKey(bits []int) string {
	b := make([]byte, len(bits))
	for i, v := range bits {
		b[i] = byte('0' + v)
	}
	return string(b)
}
