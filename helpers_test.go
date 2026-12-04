package windowintegral

import (
	"math/big"
	"testing"
)

// ratMust parses an exact rational literal such as "7/2" or "5".
func ratMust(t *testing.T, s string) *big.Rat {
	t.Helper()
	r, ok := new(big.Rat).SetString(s)
	if !ok {
		t.Fatalf("ratMust: cannot parse %q", s)
	}
	return r
}

func assertRat(t *testing.T, got *big.Rat, want string, what string) {
	t.Helper()
	wantR := ratMust(t, want)
	if got == nil {
		t.Fatalf("%s: got nil rational, want %s", what, want)
	}
	if got.Cmp(wantR) != 0 {
		t.Fatalf("%s: got %s, want %s", what, got.RatString(), want)
	}
}

func assertInt(t *testing.T, got, want int64, what string) {
	t.Helper()
	if got != want {
		t.Fatalf("%s: got %d, want %d", what, got, want)
	}
}

func assertNilRat(t *testing.T, got *big.Rat, what string) {
	t.Helper()
	if got != nil {
		t.Fatalf("%s: expected nil rational, got %s", what, got.RatString())
	}
}

func sample(at int64, value string, version int64) Sample {
	r, ok := new(big.Rat).SetString(value)
	if !ok {
		panic("sample: bad rational literal " + value)
	}
	return Sample{Time: at, Value: r, Version: version}
}

// sec is a no-op documenting that tests use a small integer time unit
// (production callers pass Unix nanoseconds).
func sec(s int64) int64 { return s }

// oracleResult is an independent reference implementation used to cross-check
// the production per-segment clipping. It partitions the window at every
// sample time and gap edge, classifies each atomic half-open interval by its
// left edge and integrates the line on the single segment that covers it.
func oracleResult(samples []Sample, gaps []Gap, w Window) Result {
	r := Result{Window: w, Area: new(big.Rat)}
	if w.End <= w.Start {
		return r
	}

	// Deterministic duplicate-time resolution matching the documented total
	// priority order (version desc, value desc, key asc).
	byTime := map[int64]Sample{}
	priorityWins := func(cand, cur Sample) bool {
		if cand.Version != cur.Version {
			return cand.Version > cur.Version
		}
		if c := cand.Value.Cmp(cur.Value); c != 0 {
			return c > 0
		}
		return SampleKey(cand) < SampleKey(cur)
	}
	for _, s := range samples {
		cur, ok := byTime[s.Time]
		if !ok || priorityWins(s, cur) {
			cp := s
			cp.Value = new(big.Rat).Set(s.Value)
			byTime[s.Time] = cp
		}
	}
	ts := make([]int64, 0, len(byTime))
	for t := range byTime {
		ts = append(ts, t)
	}
	sortInt64(ts)
	gs := NormalizeGaps(gaps)

	breakpoints := map[int64]bool{w.Start: true, w.End: true}
	for _, t := range ts {
		if t > w.Start && t < w.End {
			breakpoints[t] = true
		}
	}
	for _, g := range gs {
		if g.Start > w.Start && g.Start < w.End {
			breakpoints[g.Start] = true
		}
		if g.End > w.Start && g.End < w.End {
			breakpoints[g.End] = true
		}
	}
	bp := make([]int64, 0, len(breakpoints))
	for b := range breakpoints {
		bp = append(bp, b)
	}
	sortInt64(bp)

	inGap := func(t int64) bool {
		for _, g := range gs {
			if g.Start <= t && t < g.End {
				return true
			}
		}
		return false
	}
	segmentAt := func(t int64) (Sample, Sample, bool) {
		for i := 0; i+1 < len(ts); i++ {
			a, b := byTime[ts[i]], byTime[ts[i+1]]
			if a.Time <= t && t < b.Time {
				return a, b, true
			}
			if t == b.Time {
				// fall through to next segment whose left endpoint is t
			}
		}
		if len(ts) > 0 && ts[0] == t {
			if len(ts) > 1 {
				return byTime[ts[0]], byTime[ts[1]], true
			}
		}
		return Sample{}, Sample{}, false
	}

	for i := 0; i+1 < len(bp); i++ {
		l, rr := bp[i], bp[i+1]
		if l >= rr {
			continue
		}
		if inGap(l) {
			r.MissingTime += rr - l
			continue
		}
		a, b, ok := segmentAt(l)
		if !ok {
			continue // no defining segment: uncovered time
		}
		fl := LinearValue(a.Time, a.Value, b.Time, b.Value, l)
		fr := LinearValue(a.Time, a.Value, b.Time, b.Value, rr)
		h := big.NewRat(rr-l, 1)
		r.Area.Add(r.Area, new(big.Rat).Mul(
			new(big.Rat).Mul(new(big.Rat).Add(fl, fr), big.NewRat(1, 2)), h))
		r.CoveredTime += rr - l
		r.Segments++
	}
	if r.CoveredTime > 0 {
		r.Average = new(big.Rat).Quo(r.Area, big.NewRat(r.CoveredTime, 1))
	}
	r.UncoveredTime = w.Length() - r.CoveredTime - r.MissingTime
	return r
}

func sortInt64(in []int64) {
	for i := 1; i < len(in); i++ {
		for j := i; j > 0 && in[j-1] > in[j]; j-- {
			in[j-1], in[j] = in[j], in[j-1]
		}
	}
}

func assertResultMatchesOracle(t *testing.T, c *Curve, samples []Sample, gaps []Gap, w Window) {
	t.Helper()
	got := c.Window(w)
	want := oracleResult(samples, gaps, w)
	// Compare the mathematical outcome. The oracle decomposes at every
	// breakpoint and therefore counts atomic pieces instead of production
	// segment pairs / gap hits; those diagnostic counters are not compared.
	if got.Window != want.Window ||
		got.CoveredTime != want.CoveredTime ||
		got.MissingTime != want.MissingTime ||
		got.UncoveredTime != want.UncoveredTime ||
		!ratEqual(got.Area, want.Area) ||
		!ratEqual(got.Average, want.Average) {
		t.Fatalf("window %v mismatch with oracle:\n got: %s\nwant: %s", w, got.String(), want.String())
	}
}

// assertSameTimeline compares the semantic content of two canonical curves
// (time/value/version of samples and merged gaps), ignoring stored Key
// namespacing that the Engine adds for fragment bookkeeping.
func assertSameTimeline(t *testing.T, got, want *Curve) {
	t.Helper()
	gs, ws := got.Samples(), want.Samples()
	if len(gs) != len(ws) {
		t.Fatalf("sample count mismatch: got %d want %d\n got: %s\nwant: %s",
			len(gs), len(ws), got.CanonicalString(), want.CanonicalString())
	}
	for i := range gs {
		if gs[i].Time != ws[i].Time || gs[i].Version != ws[i].Version ||
			ratOrZero(gs[i].Value).Cmp(ratOrZero(ws[i].Value)) != 0 {
			t.Fatalf("sample %d mismatch: got T=%d V=%s Ver=%d want T=%d V=%s Ver=%d",
				i, gs[i].Time, ratOrZero(gs[i].Value).RatString(), gs[i].Version,
				ws[i].Time, ratOrZero(ws[i].Value).RatString(), ws[i].Version)
		}
	}
	gg, wg := got.Gaps(), want.Gaps()
	if len(gg) != len(wg) {
		t.Fatalf("gap count mismatch: got %+v want %+v", gg, wg)
	}
	for i := range gg {
		if gg[i] != wg[i] {
			t.Fatalf("gap %d mismatch: got %+v want %+v", i, gg[i], wg[i])
		}
	}
}
