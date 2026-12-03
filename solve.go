package clocksync

import (
	"fmt"
	"math/big"
	"sort"
)

// RoundEval is the exact rational view of one assembled round after applying
// the residence corrections and the equal-propagation elimination.
type RoundEval struct {
	Round int64

	// H = (T1 + T4 + Cf - Cb) / 2, corrected host midpoint (host time).
	H *big.Rat
	// Q = (T2 + T3) / 2, slave midpoint reading.
	Q *big.Rat
	// L = (T4 - T1) - (Cf + Cb), host interval minus total residence.
	L *big.Rat
	// X = T2 - T3, slave midpoint difference.
	X *big.Rat

	// Propagation is the equal one-way line propagation p_r at the unique
	// recovered frequency. It is nil when the feasible frequency is a
	// non-degenerate interval; use PropagationAt in that case.
	Propagation *big.Rat
}

// PropagationAt returns p_r(f) = (f*L_r + X_r) / (2f), the equal line
// propagation implied by this round for candidate frequency f. The physical
// constraint is p_r(f) >= 0 for every feasible f.
func (e RoundEval) PropagationAt(f *big.Rat) *big.Rat {
	num := new(big.Rat).Mul(f, e.L)
	num.Add(num, e.X)
	den := new(big.Rat).Mul(f, ratTwo)
	return new(big.Rat).Quo(num, den)
}

// Model is the feasible set of linear slave-clock parameters.
//
// Every feasible pair (f, o) lies on the affine relation
//
//	o = OffsetIntercept + OffsetSlope*f
//
// with f in [FreqLo, FreqHi]. In the usual multi-round case at least two
// corrected midpoints differ, which pins f exactly: FreqLo == FreqHi and
// Unique is true. A single round (or rounds sharing one corrected host
// midpoint) leaves a genuine frequency segment bounded by the supplied
// interval and the per-round propagation constraints.
type Model struct {
	// Frequency is the rational interval the caller supplied.
	Frequency FrequencyRange

	// FreqLo/FreqHi are the tight feasible frequency bounds after all
	// constraints. FreqLo == FreqHi exactly when the frequency is pinned.
	FreqLo *big.Rat
	FreqHi *big.Rat

	// OffsetIntercept and OffsetSlope define o(f) = OffsetIntercept +
	// OffsetSlope*f. For the round-derived line, OffsetSlope = -H and
	// OffsetIntercept = Q of the (shared) corrected midpoint.
	OffsetIntercept *big.Rat
	OffsetSlope     *big.Rat

	// Unique reports whether the feasible set is a single (f, o) point.
	Unique bool

	// Rounds is the exact per-round evaluation in ascending round order.
	Rounds []RoundEval
}

// OffsetAt returns the offset o corresponding to frequency f.
func (m *Model) OffsetAt(f *big.Rat) *big.Rat {
	return new(big.Rat).Add(m.OffsetIntercept, new(big.Rat).Mul(m.OffsetSlope, f))
}

// FrequencyBounds returns the feasible frequency interval.
func (m *Model) FrequencyBounds() TimeRange {
	return TimeRange{Min: new(big.Rat).Set(m.FreqLo), Max: new(big.Rat).Set(m.FreqHi)}
}

// OffsetBounds returns the inclusive range of feasible offsets.
func (m *Model) OffsetBounds() TimeRange {
	a := m.OffsetAt(m.FreqLo)
	b := m.OffsetAt(m.FreqHi)
	if a.Cmp(b) > 0 {
		a, b = b, a
	}
	return TimeRange{Min: a, Max: b}
}

// UniquePoint returns the exact (frequency, offset) when the model is pinned
// to one point. It returns ok == false for a non-degenerate feasible segment.
func (m *Model) UniquePoint() (frequency, offset *big.Rat, ok bool) {
	if !m.Unique {
		return nil, nil, false
	}
	f := new(big.Rat).Set(m.FreqLo)
	return f, m.OffsetAt(f), true
}

// PropagationAt returns the equal line propagation of the named round for the
// given candidate frequency.
func (m *Model) PropagationAt(round int64, f *big.Rat) (*big.Rat, bool) {
	for i := range m.Rounds {
		if m.Rounds[i].Round == round {
			return m.Rounds[i].PropagationAt(f), true
		}
	}
	return nil, false
}

// HostTimeRange maps a specified slave reading s through the whole feasible
// set and returns the exact inclusive range of host times h satisfying
// s = f*h + o for some feasible (f, o).
//
// Since o(f) = A + B*f,
//
//	h(f) = (s - o(f))/f = (s - A)/f - B,
//
// which is monotone on f > 0; the endpoints of [FreqLo, FreqHi] therefore
// give the range. For a pinned model the returned range is degenerate
// (Min == Max).
func (m *Model) HostTimeRange(slaveReading *big.Rat) TimeRange {
	hAt := func(f *big.Rat) *big.Rat {
		t := new(big.Rat).Sub(slaveReading, m.OffsetIntercept)
		t.Quo(t, f)
		t.Sub(t, m.OffsetSlope)
		return t
	}
	lo := hAt(m.FreqLo)
	hi := hAt(m.FreqHi)
	if lo.Cmp(hi) > 0 {
		lo, hi = hi, lo
	}
	return TimeRange{Min: lo, Max: hi}
}

// HostTimeRangeNS is the int64-nanosecond reading convenience wrapper around
// HostTimeRange. The endpoints remain exact rationals because the recovered
// rate may be rational.
func (m *Model) HostTimeRangeNS(slaveReading int64) TimeRange {
	return m.HostTimeRange(big.NewRat(slaveReading, 1))
}

// HostTimeAt maps a slave reading to host time at one explicit frequency f
// (the offset is taken from the model's affine relation).
func (m *Model) HostTimeAt(slaveReading, f *big.Rat) *big.Rat {
	o := m.OffsetAt(f)
	return new(big.Rat).Quo(new(big.Rat).Sub(slaveReading, o), f)
}

func newRoundEval(s Sample) RoundEval {
	h := new(big.Rat).Add(ratInt64(s.T1), ratInt64(s.T4))
	h.Add(h, ratInt64(s.Cf))
	h.Sub(h, ratInt64(s.Cb))
	h.Quo(h, ratTwo)

	q := new(big.Rat).Add(ratInt64(s.T2), ratInt64(s.T3))
	q.Quo(q, ratTwo)

	residence := new(big.Rat).Add(ratInt64(s.Cf), ratInt64(s.Cb))
	l := new(big.Rat).Sub(ratInt64(s.T4), ratInt64(s.T1))
	l.Sub(l, residence)

	x := new(big.Rat).Sub(ratInt64(s.T2), ratInt64(s.T3))

	return RoundEval{Round: s.Round, H: h, Q: q, L: l, X: x}
}

// Solve finds the feasible linear slave-clock model for the given rounds.
//
// All rounds are considered together; there is no outlier removal. It returns
// *IncompatibleError (wrapping ErrIncompatible) listing every conflict when
// the materials cannot be explained by one model under the frequency interval
// and non-negative equal propagation.
func Solve(samples []Sample, frequency FrequencyRange) (*Model, error) {
	if len(samples) == 0 {
		return nil, ErrNoSamples
	}
	if err := frequency.Validate(); err != nil {
		return nil, err
	}

	ordered := make([]Sample, len(samples))
	copy(ordered, samples)
	sort.SliceStable(ordered, func(i, j int) bool { return ordered[i].Round < ordered[j].Round })

	var reasons []Conflict

	seenRound := make(map[int64]struct{}, len(ordered))
	for _, s := range ordered {
		if _, dup := seenRound[s.Round]; dup {
			reasons = append(reasons, Conflict{
				Code:    ConflictDuplicateRound,
				Round:   s.Round,
				Message: "Solve received two samples with the same round number; collapse duplicates with Collector or MergeSamples",
			})
		}
		seenRound[s.Round] = struct{}{}
	}
	if len(reasons) > 0 {
		return nil, &IncompatibleError{Reasons: reasons}
	}

	evals := make([]RoundEval, len(ordered))
	for i, s := range ordered {
		evals[i] = newRoundEval(s)
	}

	// The first round defines o = Q0 - f*H0. Every other round must satisfy
	// f*(H_i - H0) = Q_i - Q0.
	base := evals[0]
	var pinnedF *big.Rat
	var pinnedRound int64

	for i := 1; i < len(evals); i++ {
		e := evals[i]
		if e.H.Cmp(base.H) == 0 {
			if e.Q.Cmp(base.Q) != 0 {
				reasons = append(reasons, Conflict{
					Code:  ConflictCollinearity,
					Round: e.Round,
					Message: fmt.Sprintf(
						"corrected midpoint (%s, %s) is parallel to round %d at H=%s but Q=%s differs; no common linear clock",
						e.H.RatString(), e.Q.RatString(), base.Round, base.H.RatString(), base.Q.RatString()),
				})
			}
			continue
		}

		f := new(big.Rat).Sub(e.Q, base.Q)
		f.Quo(f, new(big.Rat).Sub(e.H, base.H))

		if pinnedF == nil {
			pinnedF = f
			pinnedRound = e.Round
		} else if f.Cmp(pinnedF) != 0 {
			reasons = append(reasons, Conflict{
				Code:  ConflictCollinearity,
				Round: e.Round,
				Message: fmt.Sprintf(
					"round implies frequency f=%s while round %d implies f=%s; corrected midpoints are not collinear",
					f.RatString(), pinnedRound, pinnedF.RatString()),
			})
		}
	}

	if len(reasons) > 0 {
		return nil, &IncompatibleError{Reasons: reasons}
	}

	if pinnedF != nil {
		return solvePinned(frequency, evals, pinnedF, base)
	}
	return solveSegment(frequency, evals, base)
}

// solvePinned handles the case where at least two distinct corrected host
// midpoints pin the frequency to a single exact rational.
func solvePinned(frequency FrequencyRange, evals []RoundEval, f0 *big.Rat, base RoundEval) (*Model, error) {
	var reasons []Conflict

	if f0.Cmp(frequency.Min) < 0 || f0.Cmp(frequency.Max) > 0 {
		reasons = append(reasons, Conflict{
			Code:  ConflictFrequency,
			Round: 0,
			Message: fmt.Sprintf(
				"recovered slave frequency %s is outside the mandated rational interval [%s, %s]",
				f0.RatString(), frequency.Min.RatString(), frequency.Max.RatString()),
		})
	}

	for i := range evals {
		e := &evals[i]
		g := new(big.Rat).Mul(f0, e.L)
		g.Add(g, e.X) // f*L + X = 2 f p
		if g.Sign() < 0 {
			p := e.PropagationAt(f0)
			reasons = append(reasons, Conflict{
				Code:  ConflictPropagation,
				Round: e.Round,
				Message: fmt.Sprintf(
					"equal line propagation p=%s ns is negative at f=%s (f*L+X=%s); residence subtraction leaves a negative one-way propagation",
					p.RatString(), f0.RatString(), g.RatString()),
			})
			continue
		}
		e.Propagation = e.PropagationAt(f0)
	}

	if len(reasons) > 0 {
		return nil, &IncompatibleError{Reasons: reasons}
	}

	return &Model{
		Frequency:       frequency,
		FreqLo:          new(big.Rat).Set(f0),
		FreqHi:          new(big.Rat).Set(f0),
		OffsetIntercept: new(big.Rat).Set(base.Q),
		OffsetSlope:     new(big.Rat).Neg(base.H),
		Unique:          true,
		Rounds:          evals,
	}, nil
}

// solveSegment handles rounds whose corrected host midpoints all coincide
// (a single round, or multiple rounds at the same corrected midpoint). The
// frequency remains free in the supplied interval intersected with every
// propagation half-line.
func solveSegment(frequency FrequencyRange, evals []RoundEval, base RoundEval) (*Model, error) {
	var reasons []Conflict

	flo := new(big.Rat).Set(frequency.Min)
	fhi := new(big.Rat).Set(frequency.Max)

	var lowerBoundRound, upperBoundRound int64
	haveLower, haveUpper := false, false

	for i := range evals {
		e := &evals[i]
		switch e.L.Sign() {
		case 0:
			// Constraint is X >= 0 independent of f.
			if e.X.Sign() < 0 {
				reasons = append(reasons, Conflict{
					Code:  ConflictPropagation,
					Round: e.Round,
					Message: fmt.Sprintf(
						"L=0 and X=T2-T3=%s < 0 makes p=(X)/(2f) negative for every frequency",
						e.X.RatString()),
				})
			}
		case 1:
			// f*L + X >= 0  =>  f >= -X/L.
			b := new(big.Rat).Quo(new(big.Rat).Neg(e.X), e.L)
			if b.Cmp(flo) > 0 {
				flo.Set(b)
				lowerBoundRound = e.Round
				haveLower = true
			}
		case -1:
			// L<0 flips the division: f <= -X/L.
			b := new(big.Rat).Quo(new(big.Rat).Neg(e.X), e.L)
			if b.Cmp(fhi) < 0 {
				fhi.Set(b)
				upperBoundRound = e.Round
				haveUpper = true
			}
		}
	}

	if len(reasons) > 0 {
		return nil, &IncompatibleError{Reasons: reasons}
	}

	if flo.Cmp(fhi) > 0 {
		msg := fmt.Sprintf("propagation constraints tighten the frequency interval to an empty set: lower=%s", flo.RatString())
		if haveLower {
			msg += fmt.Sprintf(" (binding round %d)", lowerBoundRound)
		}
		msg += fmt.Sprintf(", upper=%s", fhi.RatString())
		if haveUpper {
			msg += fmt.Sprintf(" (binding round %d)", upperBoundRound)
		}
		reasons = append(reasons, Conflict{Code: ConflictBounds, Round: 0, Message: msg})
		return nil, &IncompatibleError{Reasons: reasons}
	}

	return &Model{
		Frequency:       frequency,
		FreqLo:          flo,
		FreqHi:          fhi,
		OffsetIntercept: new(big.Rat).Set(base.Q),
		OffsetSlope:     new(big.Rat).Neg(base.H),
		Unique:          flo.Cmp(fhi) == 0,
		Rounds:          evals,
	}, nil
}

// SynthesizeAndSolve ingests receipts through a fresh Collector, requires
// every seen round to be fully assembled (all six slots), then solves. It is
// the one-call entry point for a complete captured exchange.
func SynthesizeAndSolve(receipts []Receipt, frequency FrequencyRange) (*Model, error) {
	c := NewCollector()
	if err := c.AddAll(receipts); err != nil {
		return nil, err
	}
	if pending := c.PendingRounds(); len(pending) > 0 {
		return nil, fmt.Errorf("clocksync: rounds %v are not fully assembled (all four timestamps and both corrections required)", pending)
	}
	samples := c.Samples()
	return Solve(samples, frequency)
}
