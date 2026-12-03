package clocksync_test

import (
	"errors"
	"math/big"
	"math/rand"
	"strings"
	"testing"

	"clocksync"
)

// synthRound builds a round that is EXACTLY consistent with the linear slave
// clock S(h) = f*h + o and equal non-negative propagation p.
//
// f = num/den. The forward slave-receive host time is chosen as A = den*a
// and the backward slave-send host time as B = den*b, so that
// T2 = f*A + o = num*a + o and T3 = f*B + o = num*b + o are exact int64
// readings when o is an integer. The four timestamps are then derived from
// A, B and the corrections/propagation:
//
//	T1 = A - Cf - p,   T4 = B + Cb + p.
func synthRound(t *testing.T, round int64, f *big.Rat, offset int64, a, b, cf, cb, p int64) clocksync.Sample {
	t.Helper()
	if f == nil || f.Sign() <= 0 {
		t.Fatalf("synthRound requires positive f, got %v", f)
	}
	den := f.Denom().Int64()
	num := f.Num().Int64()
	A := den * a
	B := den * b
	if A/den != a || B/den != b {
		t.Fatalf("synthRound parameters overflow int64")
	}
	return clocksync.Sample{
		Round: round,
		T1:    A - cf - p,
		T2:    num*a + offset,
		T3:    num*b + offset,
		T4:    B + cb + p,
		Cf:    cf,
		Cb:    cb,
	}
}

func ratCmp(t *testing.T, got *big.Rat, want int64, wantDen int64) {
	t.Helper()
	w := big.NewRat(want, wantDen)
	if got == nil || got.Cmp(w) != 0 {
		t.Fatalf("rat = %v (%s), want %s", got, gotString(got), w.RatString())
	}
}

func gotString(r *big.Rat) string {
	if r == nil {
		return "<nil>"
	}
	return r.RatString()
}

func assertIncompatible(t *testing.T, err error, code clocksync.ConflictCode, round int64) *clocksync.IncompatibleError {
	t.Helper()
	var inc *clocksync.IncompatibleError
	if !errors.As(err, &inc) {
		t.Fatalf("expected *IncompatibleError, got %T: %v", err, err)
	}
	if !errors.Is(err, clocksync.ErrIncompatible) {
		t.Fatalf("error must wrap ErrIncompatible: %v", err)
	}
	foundCode, foundRound := false, false
	for _, c := range inc.Reasons {
		if c.Code == code {
			foundCode = true
		}
		if round != 0 && c.Code == code && c.Round == round {
			foundRound = true
		}
	}
	if !foundCode {
		t.Fatalf("conflict codes %v do not include %s; full error: %v", inc.Codes(), code, err)
	}
	if round != 0 && !foundRound {
		t.Fatalf("no %s conflict for round %d; reasons: %v", code, round, err)
	}
	return inc
}

func TestSolveRecoversRationalModelAcrossRounds(t *testing.T) {
	// Slave rate 1 + 100 ppm (exactly the upper edge of the ±100 ppm
	// interval), offset -50000 ns. Three rounds with different host
	// midpoints, including a zero-propagation round.
	f := clocksync.Rat(10001, 10000)
	const off int64 = -50000
	spec := clocksync.MustPPMFrequencyRange(-100, 100)

	type rp struct {
		round        int64
		a, b         int64
		cf, cb, p    int64
		wantA, wantB int64
		wantP        int64
	}
	rounds := []rp{
		{1, 1_000_000, 1_000_050, 1_200, 800, 20_000, 10_000_000_000, 10_000_500_000, 20_000},
		{2, 2_000_000, 2_000_030, 500, 2_500, 0, 20_000_000_000, 20_000_300_000, 0},
		{3, 3_000_000, 2_999_900, 3_000, 3_000, 50_000, 30_000_000_000, 29_999_000_000, 50_000},
	}

	var samples []clocksync.Sample
	for _, r := range rounds {
		samples = append(samples, synthRound(t, r.round, f, off, r.a, r.b, r.cf, r.cb, r.p))
	}

	m, err := clocksync.Solve(samples, spec)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	if !m.Unique {
		t.Fatal("three distinct midpoints must pin a unique frequency")
	}
	gotF, gotO, ok := m.UniquePoint()
	if !ok {
		t.Fatal("UniquePoint ok=false")
	}
	ratCmp(t, gotF, 10001, 10000)
	ratCmp(t, gotO, off, 1)

	ob := m.OffsetBounds()
	if ob.Min.Cmp(big.NewRat(off, 1)) != 0 || ob.Max.Cmp(big.NewRat(off, 1)) != 0 {
		t.Fatalf("offset bounds = %s..%s, want degenerate %d", ob.Min.RatString(), ob.Max.RatString(), off)
	}

	for i, r := range rounds {
		s := samples[i]
		// T2 maps back to the exact forward-arrival host time A.
		tr := m.HostTimeRangeNS(s.T2)
		if tr.Min.Cmp(big.NewRat(r.wantA, 1)) != 0 || tr.Max.Cmp(big.NewRat(r.wantA, 1)) != 0 {
			t.Fatalf("round %d T2=%d host range = %s..%s, want [%d,%d]",
				r.round, s.T2, tr.Min.RatString(), tr.Max.RatString(), r.wantA, r.wantA)
		}
		// T3 maps back to the exact backward slave-send host time B.
		tr = m.HostTimeRangeNS(s.T3)
		if tr.Min.Cmp(big.NewRat(r.wantB, 1)) != 0 || tr.Max.Cmp(big.NewRat(r.wantB, 1)) != 0 {
			t.Fatalf("round %d T3=%d host range = %s..%s, want [%d,%d]",
				r.round, s.T3, tr.Min.RatString(), tr.Max.RatString(), r.wantB, r.wantB)
		}
		if m.Rounds[i].Propagation == nil || m.Rounds[i].Propagation.Cmp(big.NewRat(r.wantP, 1)) != 0 {
			t.Fatalf("round %d propagation = %v, want %d", r.round, m.Rounds[i].Propagation, r.wantP)
		}
		// Direct inverse mapping agrees with the range singleton.
		if h := m.HostTimeAt(big.NewRat(s.T2, 1), gotF); h.Cmp(big.NewRat(r.wantA, 1)) != 0 {
			t.Fatalf("round %d HostTimeAt(T2) = %s want %d", r.round, h.RatString(), r.wantA)
		}
	}
}

func TestSolveLowerRateAtIntervalEdge(t *testing.T) {
	f := clocksync.Rat(9999, 10000) // -100 ppm, lower edge
	spec := clocksync.MustPPMFrequencyRange(-100, 100)
	s1 := synthRound(t, 1, f, 777, 500_000, 500_010, 100, 200, 1234)
	s2 := synthRound(t, 2, f, 777, 900_000, 899_900, 0, 0, 1)
	m, err := clocksync.Solve([]clocksync.Sample{s1, s2}, spec)
	if err != nil {
		t.Fatalf("Solve at lower edge: %v", err)
	}
	gotF, gotO, ok := m.UniquePoint()
	if !ok {
		t.Fatal("expected unique model")
	}
	ratCmp(t, gotF, 9999, 10000)
	ratCmp(t, gotO, 777, 1)
	tr := m.HostTimeRangeNS(s1.T2)
	if tr.Min.Cmp(big.NewRat(5_000_000_000, 1)) != 0 { // den*a = 10000*500000
		t.Fatalf("T2 host range min = %s, want 5000000000", tr.Min.RatString())
	}
}

func TestSolveFrequencyOutsideIntervalIsIncompatible(t *testing.T) {
	f := clocksync.Rat(10001, 10000) // +100 ppm
	spec := clocksync.MustPPMFrequencyRange(-50, 50)
	s1 := synthRound(t, 1, f, 0, 1_000_000, 1_000_001, 10, 20, 100)
	s2 := synthRound(t, 2, f, 0, 2_000_000, 1_999_999, 10, 20, 100)
	_, err := clocksync.Solve([]clocksync.Sample{s1, s2}, spec)
	inc := assertIncompatible(t, err, clocksync.ConflictFrequency, 0)
	if len(inc.Reasons) != 1 {
		t.Fatalf("expected exactly one frequency conflict, got %+v", inc.Reasons)
	}
}

func TestSolveNegativePropagationNamesTheBadRound(t *testing.T) {
	// Three mutually collinear rounds sharing f=1,o=0; the third has p<0.
	// The solver must report round 3 rather than dropping it (or any round).
	s1 := synthRound(t, 1, clocksync.Rat(1, 1), 0, 10_000, 10_000, 10, 20, 1000)
	s2 := synthRound(t, 2, clocksync.Rat(1, 1), 0, 20_000, 20_000, 10, 20, 0)
	s3 := synthRound(t, 3, clocksync.Rat(1, 1), 0, 30_000, 30_000, 10, 20, -7)

	spec := clocksync.MustFrequencyRange(clocksync.Rat(1, 2), clocksync.Rat(2, 1))
	_, err := clocksync.Solve([]clocksync.Sample{s1, s2, s3}, spec)
	inc := assertIncompatible(t, err, clocksync.ConflictPropagation, 3)

	var bad *clocksync.Conflict
	for i := range inc.Reasons {
		if inc.Reasons[i].Code == clocksync.ConflictPropagation && inc.Reasons[i].Round == 3 {
			bad = &inc.Reasons[i]
		}
	}
	if bad == nil {
		t.Fatal("missing round-3 propagation conflict")
	}
	if got := bad.Message; !strings.Contains(got, "-7") {
		t.Fatalf("conflict message should carry the negative p value, got: %s", got)
	}
	// Rounds with p >= 0 must not be accused.
	for _, c := range inc.Reasons {
		if c.Code == clocksync.ConflictPropagation && (c.Round == 1 || c.Round == 2) {
			t.Fatalf("valid round %d wrongly reported: %v", c.Round, c)
		}
	}
}

func TestSolveCollinearityConflictKeepsAllRounds(t *testing.T) {
	// Rounds 1 and 2 share f=1; round 3 was synthesized with f=2, so the
	// three corrected midpoints are not collinear under one clock.
	s1 := synthRound(t, 1, clocksync.Rat(1, 1), 0, 1_000, 1_000, 0, 0, 10)
	s2 := synthRound(t, 2, clocksync.Rat(1, 1), 0, 2_000, 2_000, 0, 0, 10)
	s3 := synthRound(t, 3, clocksync.Rat(2, 1), 0, 3_000, 3_000, 0, 0, 10)
	spec := clocksync.MustFrequencyRange(clocksync.Rat(1, 2), clocksync.Rat(3, 1))

	_, err := clocksync.Solve([]clocksync.Sample{s3, s1, s2}, spec) // unsorted input
	inc := assertIncompatible(t, err, clocksync.ConflictCollinearity, 3)
	msg := inc.Error()
	if !strings.Contains(msg, "round 3") ||
		!strings.Contains(msg, "5/2") || !strings.Contains(msg, "f=1;") {
		t.Fatalf("error should identify round 3 and the competing frequencies: %s", msg)
	}
}

func TestSolveParallelMidpointsSameHDifferentQ(t *testing.T) {
	base := synthRound(t, 1, clocksync.Rat(1, 1), 0, 1_000, 1_000, 10, 20, 5)
	// Round 2 keeps the same corrected host midpoint H but shifts the slave
	// midpoint Q by 50 (T2 += 100).
	other := base
	other.Round = 2
	other.T2 += 100

	_, err := clocksync.Solve([]clocksync.Sample{base, other},
		clocksync.MustFrequencyRange(clocksync.Rat(1, 2), clocksync.Rat(2, 1)))
	assertIncompatible(t, err, clocksync.ConflictCollinearity, 2)
}

func TestSolveSingleRoundProducesFrequencySegmentAndRange(t *testing.T) {
	// Hand-computed exact scenario:
	// T1=85 T2=100 T3=100 T4=125 Cf=10 Cb=20
	// H=(85+125+10-20)/2=100, Q=100, L=(125-85)-30=10, X=0.
	// p(f) = f*10/(2f) = 5 >= 0 for all f>0, so the whole supplied
	// interval [1/2, 3/2] survives. o(f) = 100 - 100 f.
	s := clocksync.Sample{Round: 1, T1: 85, T2: 100, T3: 100, T4: 125, Cf: 10, Cb: 20}
	spec := clocksync.MustFrequencyRange(clocksync.Rat(1, 2), clocksync.Rat(3, 2))

	m, err := clocksync.Solve([]clocksync.Sample{s}, spec)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	if m.Unique {
		t.Fatal("single round cannot pin frequency")
	}
	ratCmp(t, m.FreqLo, 1, 2)
	ratCmp(t, m.FreqHi, 3, 2)

	ob := m.OffsetBounds()
	ratCmp(t, ob.Min, -50, 1)
	ratCmp(t, ob.Max, 50, 1)

	// s=200: h(f)=100 + 100/f, decreasing in f -> [500/3, 300].
	tr := m.HostTimeRangeNS(200)
	ratCmp(t, tr.Min, 500, 3)
	ratCmp(t, tr.Max, 300, 1)
	if lo, hi, ok := tr.Int64Envelope(); !ok || lo != 166 || hi != 300 {
		t.Fatalf("Int64Envelope of [500/3,300] = (%d,%d,%v), want (166,300,true)", lo, hi, ok)
	}

	// s=Q=100 maps to H=100 for every feasible f.
	tr = m.HostTimeRangeNS(100)
	ratCmp(t, tr.Min, 100, 1)
	ratCmp(t, tr.Max, 100, 1)

	// s=0: h(f)=100 - 100/f, increasing -> [-100, 100/3].
	tr = m.HostTimeRangeNS(0)
	ratCmp(t, tr.Min, -100, 1)
	ratCmp(t, tr.Max, 100, 3)
	if lo, hi, ok := tr.Int64Envelope(); !ok || lo != -100 || hi != 34 {
		t.Fatalf("Int64Envelope of [-100,100/3] = (%d,%d,%v), want (-100,34,true)", lo, hi, ok)
	}

	// Rational reading s=150: h(f)=100 + 50/f -> [400/3, 200].
	tr = m.HostTimeRange(clocksync.Rat(150, 1))
	ratCmp(t, tr.Min, 400, 3)
	ratCmp(t, tr.Max, 200, 1)

	// Every interior candidate maps inside the reported range.
	for _, f := range []*big.Rat{clocksync.Rat(1, 2), clocksync.Rat(3, 4), clocksync.Rat(1, 1), clocksync.Rat(5, 4), clocksync.Rat(3, 2)} {
		h := m.HostTimeAt(clocksync.Rat(200, 1), f)
		if h.Cmp(trMin(t, m, 200)) < 0 || h.Cmp(trMax(t, m, 200)) > 0 {
			t.Fatalf("interior f=%s maps h=%s outside reported range", f.RatString(), h.RatString())
		}
	}
}

func trMin(t *testing.T, m *clocksync.Model, s int64) *big.Rat {
	t.Helper()
	return m.HostTimeRangeNS(s).Min
}

func trMax(t *testing.T, m *clocksync.Model, s int64) *big.Rat {
	t.Helper()
	return m.HostTimeRangeNS(s).Max
}

func TestSolvePropagationBoundsTrimFrequencySegment(t *testing.T) {
	// a=100,b=200,p=0,f=1,o=0 with no corrections:
	// T1=100 T4=200 T2=100 T3=200.
	// H=Q=150, L=100, X=-100 -> 100f-100>=0 -> f>=1.
	sUp := synthRound(t, 1, clocksync.Rat(1, 1), 0, 100, 200, 0, 0, 0)
	m, err := clocksync.Solve([]clocksync.Sample{sUp},
		clocksync.MustFrequencyRange(clocksync.Rat(1, 2), clocksync.Rat(3, 2)))
	if err != nil {
		t.Fatal(err)
	}
	ratCmp(t, m.FreqLo, 1, 1)
	ratCmp(t, m.FreqHi, 3, 2)
	// s=T2=100 -> h(f)=150-50/f -> at f=1 h=100 (true A), at 3/2 h=350/3.
	tr := m.HostTimeRangeNS(100)
	ratCmp(t, tr.Min, 100, 1)
	ratCmp(t, tr.Max, 350, 3)

	// Mirror case: L=-100, X=100 -> f<=1; range for T3=100 is [50,100].
	sDn := synthRound(t, 1, clocksync.Rat(1, 1), 0, 200, 100, 0, 0, 0)
	m2, err := clocksync.Solve([]clocksync.Sample{sDn},
		clocksync.MustFrequencyRange(clocksync.Rat(1, 2), clocksync.Rat(3, 2)))
	if err != nil {
		t.Fatal(err)
	}
	ratCmp(t, m2.FreqLo, 1, 2)
	ratCmp(t, m2.FreqHi, 1, 1)
	tr2 := m2.HostTimeRangeNS(100)
	ratCmp(t, tr2.Min, 50, 1)
	ratCmp(t, tr2.Max, 100, 1)

	// Interval entirely on the infeasible side -> empty intersection error.
	_, err = clocksync.Solve([]clocksync.Sample{sUp},
		clocksync.MustFrequencyRange(clocksync.Rat(1, 2), clocksync.Rat(9, 10)))
	assertIncompatible(t, err, clocksync.ConflictBounds, 0)
}

func TestSolveRejectsEmptyAndInvalidInputs(t *testing.T) {
	if _, err := clocksync.Solve(nil, clocksync.MustPPMFrequencyRange(-10, 10)); !errors.Is(err, clocksync.ErrNoSamples) {
		t.Fatalf("empty samples err = %v, want ErrNoSamples", err)
	}
	s := synthRound(t, 1, clocksync.Rat(1, 1), 0, 10, 10, 0, 0, 1)
	for _, fr := range []clocksync.FrequencyRange{
		{Min: nil, Max: clocksync.Rat(2, 1)},
		{Min: clocksync.Rat(0, 1), Max: clocksync.Rat(2, 1)},
		{Min: clocksync.Rat(-1, 1), Max: clocksync.Rat(2, 1)},
		{Min: clocksync.Rat(2, 1), Max: clocksync.Rat(1, 1)},
	} {
		if _, err := clocksync.Solve([]clocksync.Sample{s}, fr); !errors.Is(err, clocksync.ErrInvalidFrequencyRange) {
			t.Fatalf("freq %s..%s: err = %v, want ErrInvalidFrequencyRange", fr.Min, fr.Max, err)
		}
	}
	if _, err := clocksync.NewFrequencyRange(clocksync.Rat(1, 1), clocksync.Rat(1, 2)); !errors.Is(err, clocksync.ErrInvalidFrequencyRange) {
		t.Fatalf("NewFrequencyRange did not reject Min>Max: %v", err)
	}
	if _, err := clocksync.PPMFrequencyRange(100, -100); !errors.Is(err, clocksync.ErrInvalidFrequencyRange) {
		t.Fatalf("PPM bounds err = %v", err)
	}
}

func TestSynthesizeAndSolveEndToEndShuffled(t *testing.T) {
	f := clocksync.Rat(10001, 10000)
	samples := []clocksync.Sample{
		synthRound(t, 10, f, -10, 1_000_000, 1_000_100, 100, 200, 5_000),
		synthRound(t, 20, f, -10, 2_000_000, 1_999_950, 300, 400, 8_000),
		synthRound(t, 30, f, -10, 3_000_000, 3_000_020, 0, 0, 0),
	}
	var receipts []clocksync.Receipt
	for _, s := range samples {
		receipts = append(receipts, s.Receipts()...)
	}
	// Deterministic Fisher-Yates shuffle of all 18 receipts.
	rng := rand.New(rand.NewSource(20261204))
	rng.Shuffle(len(receipts), func(i, j int) { receipts[i], receipts[j] = receipts[j], receipts[i] })
	// Sprinkle identical duplicates into the stream.
	receipts = append(receipts, samples[1].Receipts()[0], samples[2].Receipts()[5], samples[0].Receipts()[2])

	m, err := clocksync.SynthesizeAndSolve(receipts, clocksync.MustPPMFrequencyRange(-100, 100))
	if err != nil {
		t.Fatalf("SynthesizeAndSolve: %v", err)
	}
	if !m.Unique {
		t.Fatal("expected unique model from 3 rounds")
	}
	gotF, gotO, _ := m.UniquePoint()
	ratCmp(t, gotF, 10001, 10000)
	ratCmp(t, gotO, -10, 1)
	// Round 3 has p=0 and T2 maps exactly to A3 = 30_000_000_000.
	tr := m.HostTimeRangeNS(samples[2].T2)
	ratCmp(t, tr.Min, 30_000_000_000, 1)
}

func TestSynthesizeAndSolveRejectsIncompleteRound(t *testing.T) {
	s := synthRound(t, 1, clocksync.Rat(1, 1), 0, 100, 100, 1, 2, 3)
	rs := s.Receipts()[:5] // drop Cb (last receipt)
	_, err := clocksync.SynthesizeAndSolve(rs, clocksync.MustPPMFrequencyRange(-100, 100))
	if err == nil || !strings.Contains(err.Error(), "not fully assembled") {
		t.Fatalf("expected incomplete-round error, got %v", err)
	}
}

func TestCollectorConcurrentAdds(t *testing.T) {
	c := clocksync.NewCollector()
	done := make(chan struct{})
	for g := 0; g < 8; g++ {
		g := g
		go func() {
			defer func() { done <- struct{}{} }()
			for r := int64(0); r < 50; r++ {
				round := int64(g*50 + int(r))
				s := clocksync.Sample{Round: round, T1: round, T2: round + 1, T3: round + 2, T4: round + 3, Cf: 1, Cb: 2}
				for _, rc := range s.Receipts() {
					if err := c.Add(rc); err != nil {
						t.Errorf("concurrent Add: %v", err)
						return
					}
				}
			}
		}()
	}
	for g := 0; g < 8; g++ {
		<-done
	}
	got := c.Samples()
	if len(got) != 400 {
		t.Fatalf("concurrent assembly produced %d samples, want 400", len(got))
	}
}
