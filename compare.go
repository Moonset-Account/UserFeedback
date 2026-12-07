package disccompare

import "math"

// Compare compares all offset differences obtainable from the two allowed
// device offset ranges. Only deltas whose sample windows overlap are
// evaluated; deltas with no overlap cannot provide evidence.
func Compare(a, b Reading) (*Report, error) {
	return CompareWithOptions(a, b, Options{
		ConflictContext: DefaultConflictContext,
		ConflictLimit:   DefaultConflictLimit,
	})
}

// CompareWithOptions behaves like Compare and applies output limits/context.
func CompareWithOptions(a, b Reading, opts Options) (*Report, error) {
	ctx, limitAll, conflictLimit, err := normalizeOptions(opts)
	if err != nil {
		return nil, err
	}

	ma, err := prepareReading(a)
	if err != nil {
		return nil, err
	}
	mb, err := prepareReading(b)
	if err != nil {
		return nil, err
	}

	dMin := b.OffsetRange.Min - a.OffsetRange.Max
	dMax := b.OffsetRange.Max - a.OffsetRange.Min
	report := &Report{FeasibleDeltaRange: Interval{Start: dMin, End: dMax + 1}}

	// d = i - j for aligned A index i and B index j. Any actual pair has
	// d in [1-len(B), len(A)-1].
	evalMin := dMin
	evalMax := dMax
	if ma.n > 0 && mb.n > 0 {
		evalMin = maxInt(evalMin, 1-mb.n)
		evalMax = minInt(evalMax, ma.n-1)
	} else {
		evalMin = 1
		evalMax = 0
	}

	for delta := evalMin; delta <= evalMax; delta++ {
		ev := evaluateDelta(ma, mb, delta, ctx, limitAll, conflictLimit)
		report.Evaluations = append(report.Evaluations, ev)
		if ev.Status == StatusCompatible {
			report.Compatible = append(report.Compatible, ev)
		}
		if len(ev.Conflicts) > 0 {
			report.Contradictions = append(report.Contradictions, ev.Conflicts[0])
		}
	}

	return report, nil
}

// EvaluateDelta evaluates one explicit delta without restricting it to the
// offset ranges. It is useful for inspecting a candidate found by Compare or
// for locating every contradiction at a known alignment.
func EvaluateDelta(a, b Reading, delta int, opts Options) (Evaluation, error) {
	ctx, limitAll, conflictLimit, err := normalizeOptions(opts)
	if err != nil {
		return Evaluation{}, err
	}
	ma, err := prepareReading(a)
	if err != nil {
		return Evaluation{}, err
	}
	mb, err := prepareReading(b)
	if err != nil {
		return Evaluation{}, err
	}
	return evaluateDelta(ma, mb, delta, ctx, limitAll, conflictLimit), nil
}

// FindConflicts returns all unequal jointly readable pairs for delta. The
// returned conflicts include context windows; limit <= 0 means all conflicts.
func FindConflicts(a, b Reading, delta int, context, limit int) ([]Conflict, error) {
	opts := Options{ConflictContext: context, ConflictLimit: limit}
	if limit == 0 {
		opts.ConflictLimit = -1
	}
	ev, err := EvaluateDelta(a, b, delta, opts)
	if err != nil {
		return nil, err
	}
	return ev.Conflicts, nil
}

// CompatibleDeltas returns the delta values marked compatible in report.
func CompatibleDeltas(report *Report) []int {
	if report == nil {
		return nil
	}
	out := make([]int, 0, len(report.Compatible))
	for _, ev := range report.Compatible {
		out = append(out, ev.Delta)
	}
	return out
}

func normalizeOptions(opts Options) (context int, limitAll bool, limit int, err error) {
	context = opts.ConflictContext
	if context < 0 {
		return 0, false, 0, ErrInvalidOptions
	}

	limit = opts.ConflictLimit
	switch {
	case limit == 0:
		limit = DefaultConflictLimit
	case limit < 0:
		limitAll = true
		limit = math.MaxInt
	}
	return context, limitAll, limit, nil
}

func evaluateDelta(ma, mb *readingModel, delta, context int, limitAll bool, conflictLimit int) Evaluation {
	ev := Evaluation{Delta: delta}

	// Deterministic representative feasible placement. Compare only needs
	// delta for alignment; the representative makes Disc intervals concrete.
	if aLo, aHi, ok := feasibleOffsetA(ma.reading.OffsetRange, mb.reading.OffsetRange, delta); ok {
		ev.OffsetA = aLo
		ev.OffsetB = aLo + delta
		ev.OffsetARange = Interval{Start: aLo, End: aHi + 1}
	}

	iLo := maxInt(0, delta)
	iHi := minInt(ma.n, mb.n+delta)
	if iLo > iHi {
		iLo, iHi = 0, 0
	}

	runStart := -1
	flushRun := func(end int) {
		if runStart < 0 {
			return
		}
		aSpan := ma.span(runStart, end, false)
		bSpan := mb.span(runStart-delta, end-delta, false)
		ev.MatchIntervals = append(ev.MatchIntervals, SharedInterval{
			Disc: Interval{Start: ev.OffsetA + runStart, End: ev.OffsetA + end},
			A:    aSpan,
			B:    bSpan,
		})
		runStart = -1
	}

	for i := iLo; i < iHi; i++ {
		j := i - delta
		if !ma.readable(i) || !mb.readable(j) {
			flushRun(i)
			continue
		}

		ev.ComparableSamples++
		sa := ma.samples[i]
		sb := mb.samples[j]
		if sa == sb {
			ev.MatchedSamples++
			if runStart < 0 {
				runStart = i
			}
			continue
		}

		flushRun(i)
		ev.ConflictCount++
		if limitAll || len(ev.Conflicts) < conflictLimit {
			ev.Conflicts = append(ev.Conflicts, buildConflict(
				delta, i, j, iLo, iHi, context, ma, mb, sa, sb,
			))
		}
	}
	flushRun(iHi)

	switch {
	case ev.ConflictCount > 0:
		ev.Status = StatusContradiction
	case ev.ComparableSamples == 0:
		ev.Status = StatusNoEvidence
	default:
		ev.Status = StatusCompatible
	}
	return ev
}

func feasibleOffsetA(aRange, bRange OffsetRange, delta int) (int, int, bool) {
	lo := maxInt(aRange.Min, bRange.Min-delta)
	hi := minInt(aRange.Max, bRange.Max-delta)
	if lo > hi {
		return 0, 0, false
	}
	return lo, hi, true
}

func buildConflict(
	delta, i, j, scanLo, scanHi, context int,
	ma, mb *readingModel,
	aValue, bValue Sample,
) Conflict {
	winLoA := clampInt(i-context, scanLo, scanHi)
	winHiA := clampInt(i+context+1, scanLo, scanHi)
	if winHiA <= winLoA {
		winLoA, winHiA = i, i+1
	}
	winLoB := winLoA - delta
	winHiB := winHiA - delta

	return Conflict{
		Delta:         delta,
		AtA:           i,
		AtB:           j,
		A:             ma.refAt(i),
		B:             mb.refAt(j),
		AValue:        aValue,
		BValue:        bValue,
		WindowA:       ma.span(winLoA, winHiA, true),
		WindowB:       mb.span(winLoB, winHiB, true),
		WindowContext: context,
	}
}
