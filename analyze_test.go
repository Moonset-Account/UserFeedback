package owdmeasure

import (
	"math"
	"testing"
)

// approxEqual compares floats, treating equal infinities as equal.
func approxEqual(t *testing.T, name string, got, want, tol float64) {
	t.Helper()
	if math.IsInf(want, 1) {
		if !math.IsInf(got, 1) {
			t.Fatalf("%s: got %v, want +Inf", name, got)
		}
		return
	}
	if math.IsInf(want, -1) {
		if !math.IsInf(got, -1) {
			t.Fatalf("%s: got %v, want -Inf", name, got)
		}
		return
	}
	if math.Abs(got-want) > tol {
		t.Fatalf("%s: got %.9f, want %.9f (tol %.2e)", name, got, want, tol)
	}
}

func assertIV(t *testing.T, name string, got *Interval, wantLo, wantHi, tol float64) {
	t.Helper()
	if got == nil {
		t.Fatalf("%s: got nil interval, want [%g,%g]", name, wantLo, wantHi)
	}
	approxEqual(t, name+".Lower", got.Lower, wantLo, tol)
	approxEqual(t, name+".Upper", got.Upper, wantHi, tol)
	if got.Lower > got.Upper+tol {
		t.Fatalf("%s: inverted interval %+v", name, got)
	}
}

// raw wraps an absolute tick count into a fixed-width raw counter value.
func raw(abs uint64, width uint) uint64 {
	if width >= 64 {
		return abs
	}
	return abs % (uint64(1) << width)
}

// TestNormalFrequencyUncertainty: two exact probes; OWDs and the adjacent
// OWD variation carry only the frequency uncertainty, and offset cancels.
func TestNormalFrequencyUncertainty(t *testing.T) {
	const width uint = 32
	const hz = 1_000_000.0
	clk := Clock{Width: width, FreqMin: hz * 0.99, FreqMax: hz * 1.01}
	// send every 1000 ticks; receive 100 ticks later (OWD 100 ticks), then
	// 130 ticks later (OWD 130 ticks).
	in := DirectionInput{
		Name:      "A->B",
		Clock:     clk,
		Transmits: []Transmit{{1, 100000}, {2, 101000}},
		Acks:      []Ack{{Seq: 1, ReceiveTick: 100100}, {Seq: 2, ReceiveTick: 101130}},
	}
	res := analyzeDirection(in)
	if len(res.AnyError) != 0 {
		t.Fatalf("unexpected errors: %v", res.AnyError)
	}
	if len(res.Samples) != 2 {
		t.Fatalf("want 2 samples, got %d", len(res.Samples))
	}
	for _, s := range res.Samples {
		if s.Quality != QualityExact {
			t.Fatalf("seq %d quality = %s, want exact", s.Seq, s.Quality)
		}
	}
	// 100 ticks / 1.01MHz <= OWD <= 100 ticks / 0.99MHz
	assertIV(t, "owd1", res.Samples[0].OWD, 100/(hz*1.01), 100/(hz*0.99), 1e-12)
	assertIV(t, "owd2", res.Samples[1].OWD, 130/(hz*1.01), 130/(hz*0.99), 1e-12)

	if len(res.Segments) != 1 || !res.Segments[0].Usable {
		t.Fatalf("want one usable segment, got %+v", res.Segments)
	}
	pairs := res.Segments[0].Pairs
	if len(pairs) != 1 || !pairs[0].Usable {
		t.Fatalf("want one usable pair, got %+v", pairs)
	}
	// delta = OWD2 - OWD1 => [130/1.01M - 100/0.99M, 130/0.99M - 100/1.01M]
	wantLo := 130/(hz*1.01) - 100/(hz*0.99)
	wantHi := 130/(hz*0.99) - 100/(hz*1.01)
	assertIV(t, "delta", &pairs[0].Delta, wantLo, wantHi, 1e-15)
	// Baseline is the minimum-OWD sample (the first one).
	assertIV(t, "baseline", res.Segments[0].Baseline, 100/(hz*1.01), 100/(hz*0.99), 1e-12)
}

// TestIndependentWraps: each end uses a narrow counter and wraps several
// times; reconstruction must match the no-wrap absolute timeline.
func TestIndependentWraps(t *testing.T) {
	const width uint = 8 // modulus 256
	clk := Clock{Width: width, FreqMin: 990, FreqMax: 1010}
	var tx []Transmit
	var ax []Ack
	// 6 probes spaced 200 ticks apart (each step wraps the 8-bit counter).
	for i := uint64(0); i < 6; i++ {
		send := 100 + i*200
		recv := send + 50
		tx = append(tx, Transmit{Seq: i + 1, SendTick: raw(send, width)})
		ax = append(ax, Ack{Seq: i + 1, ReceiveTick: raw(recv, width)})
	}
	res := analyzeDirection(DirectionInput{Name: "wrap", Clock: clk, Transmits: tx, Acks: ax})
	if len(res.AnyError) != 0 {
		t.Fatalf("unexpected errors: %v", res.AnyError)
	}
	for _, s := range res.Samples {
		if s.Quality != QualityExact {
			t.Fatalf("seq %d quality %s", s.Seq, s.Quality)
		}
		// Every true OWD is 50 ticks.
		assertIV(t, "wrapped owd", s.OWD, 50.0/1010, 50.0/990, 1e-12)
	}
}

// TestRetransmissionAmbiguity: two replies for one probe bound the receive
// instant to a span, widening the OWD interval but keeping it valid.
func TestRetransmissionAmbiguity(t *testing.T) {
	const width uint = 16
	clk := Clock{Width: width, FreqMin: 1000, FreqMax: 1000} // exact freq
	in := DirectionInput{
		Name:      "rtx",
		Clock:     clk,
		Transmits: []Transmit{{1, 0}, {2, 1000}},
		Acks: []Ack{
			{Seq: 1, ReceiveTick: 100, RetransmitID: 1},
			{Seq: 1, ReceiveTick: 180, RetransmitID: 2},
			{Seq: 2, ReceiveTick: 1090},
		},
	}
	res := analyzeDirection(in)
	s1 := res.Samples[0]
	if s1.Quality != QualityAmbiguous {
		t.Fatalf("want ambiguous, got %s", s1.Quality)
	}
	if len(s1.AmbiguitySources) == 0 || s1.AmbiguitySources[0] != "retransmit" {
		t.Fatalf("want retransmit source, got %v", s1.AmbiguitySources)
	}
	// OWD somewhere in [100,180] ticks at 1000 Hz.
	assertIV(t, "rtx owd", s1.OWD, 0.100, 0.180, 1e-12)
	if res.Samples[1].Quality != QualityExact {
		t.Fatalf("seq2 should be exact")
	}
	// Pair remains usable (both confirmed, same path) but spans the ambiguity.
	p := res.Segments[0].Pairs[0]
	if !p.Usable {
		t.Fatalf("pair should stay usable across ambiguity: %+v", p)
	}
	// delta = [0.09-0.18, 0.09-0.10] = [-0.09, -0.01]
	assertIV(t, "rtx delta", &p.Delta, -0.09, -0.01, 1e-12)
}

// TestGroupAckEnvelope: a grouped reply only bounds receive instants; every
// member gets the envelope intersected with its own send time.
func TestGroupAckEnvelope(t *testing.T) {
	const width uint = 16
	clk := Clock{Width: width, FreqMin: 1000, FreqMax: 1000}
	in := DirectionInput{
		Name:      "grp",
		Clock:     clk,
		Transmits: []Transmit{{1, 1000}, {2, 2000}, {3, 3000}},
		GroupAcks: []GroupAck{{FirstSeq: 1, LastSeq: 3, LoTick: 3050, HiTick: 3200}},
	}
	res := analyzeDirection(in)
	for _, s := range res.Samples {
		if s.Quality != QualityAmbiguous {
			t.Fatalf("seq %d want ambiguous, got %s", s.Seq, s.Quality)
		}
	}
	// seq1: recv in [3050,3200], send 1000 => [2050,2200] ticks.
	assertIV(t, "g1", res.Samples[0].OWD, 2.050, 2.200, 1e-12)
	// seq3: recv in [3050,3200], send 3000 => [50,200] ticks.
	assertIV(t, "g3", res.Samples[2].OWD, 0.050, 0.200, 1e-12)
	// A member sent after the group's last observed tick cannot be covered:
	// it stays missing and the structural problem is reported.
	in2 := DirectionInput{
		Name:      "grp2",
		Clock:     clk,
		Transmits: []Transmit{{10, 5000}, {11, 6000}},
		GroupAcks: []GroupAck{{FirstSeq: 10, LastSeq: 11, LoTick: 5500, HiTick: 5800}},
	}
	r2 := analyzeDirection(in2)
	if len(r2.AnyError) == 0 {
		t.Fatalf("uncovered late group member must be reported")
	}
	if r2.Samples[1].Quality != QualityMissing {
		t.Fatalf("seq11 sent after group end must remain missing, got %q", r2.Samples[1].Quality)
	}
	// seq10 is still covered with the send-clamped lower bound: [500,800] ticks.
	assertIV(t, "g10", r2.Samples[0].OWD, 0.500, 0.800, 1e-12)
}

// TestMissingSampleSplitsUsability: a gap marks the adjacent pair unusable
// and the segment is only usable when another good pair exists.
func TestMissingSampleSplitsUsability(t *testing.T) {
	clk := Clock{Width: 32, FreqMin: 1000, FreqMax: 1000}
	in := DirectionInput{
		Name:      "gap",
		Clock:     clk,
		Transmits: []Transmit{{1, 0}, {2, 100}, {3, 200}},
		Acks:      []Ack{{Seq: 1, ReceiveTick: 10}, {Seq: 3, ReceiveTick: 210}}, // seq 2 missing
	}
	res := analyzeDirection(in)
	if res.Samples[1].Quality != QualityMissing || res.Samples[1].OWD != nil {
		t.Fatalf("seq2 must be missing, got %+v", res.Samples[1])
	}
	pairs := res.Segments[0].Pairs
	if len(pairs) != 2 {
		t.Fatalf("want 2 adjacency pairs, got %d", len(pairs))
	}
	for _, p := range pairs {
		if p.Usable || p.Reason != "missing_sample" {
			t.Fatalf("pairs around gap must be unusable, got %+v", p)
		}
	}
	if res.Segments[0].Usable {
		t.Fatalf("segment with no fully confirmed adjacency must not be usable")
	}
	if res.Segments[0].Baseline == nil {
		t.Fatalf("baseline should still be derived from confirmed samples")
	}
}

// TestPathChangeIndependentBaselines: each side of a change keeps its own
// baseline and cross-boundary pairs are excluded.
func TestPathChangeIndependentBaselines(t *testing.T) {
	clk := Clock{Width: 32, FreqMin: 1000, FreqMax: 1000}
	in := DirectionInput{
		Name:  "pc",
		Clock: clk,
		Transmits: []Transmit{
			{1, 0}, {2, 100}, {3, 200}, {4, 300},
		},
		// path 1 OWD 10 ticks; path 2 OWD 80 ticks.
		Acks:        []Ack{{Seq: 1, ReceiveTick: 10}, {Seq: 2, ReceiveTick: 110}, {Seq: 3, ReceiveTick: 280}, {Seq: 4, ReceiveTick: 380}},
		PathChanges: []PathChange{{AtSeq: 3}},
	}
	res := analyzeDirection(in)
	if len(res.Segments) != 2 {
		t.Fatalf("want 2 segments, got %d: %+v", len(res.Segments), res.Segments)
	}
	seg0, seg1 := res.Segments[0], res.Segments[1]
	assertIV(t, "base0", seg0.Baseline, 0.010, 0.010, 1e-12)
	assertIV(t, "base1", seg1.Baseline, 0.080, 0.080, 1e-12)
	if len(seg0.SampleSeqs) != 2 || len(seg1.SampleSeqs) != 2 {
		t.Fatalf("segment membership wrong: %+v %+v", seg0.SampleSeqs, seg1.SampleSeqs)
	}
	// Two within-segment usable pairs; the cross-boundary pair is excluded.
	if !seg0.Usable || !seg1.Usable {
		t.Fatalf("both segments should be usable")
	}
	for _, p := range seg0.Pairs {
		if p.FromSeq == 2 && p.ToSeq == 3 {
			t.Fatalf("cross-change pair leaked into segment 0")
		}
	}
	// Cross-boundary pairs are excluded from both segments, while sample path
	// indices still record the change.
	if res.Samples[1].PathIndex == res.Samples[2].PathIndex {
		t.Fatalf("path index must change at seq 3")
	}
	if seg0.EndSeq != 2 || seg1.StartSeq != 3 {
		t.Fatalf("segment boundaries wrong: %+v %+v", seg0, seg1)
	}
}

// TestCrossDirectionContradiction: each direction has valid non-negative OWDs,
// but their minimum round-trip sum exceeds the observed RTT window, so no
// joint explanation exists.
func TestCrossDirectionContradiction(t *testing.T) {
	clk := Clock{Width: 32, FreqMin: 1000, FreqMax: 1000}
	ab := DirectionInput{
		Name: "A->B", Clock: clk,
		Transmits: []Transmit{{1, 0}},
		Acks:      []Ack{{Seq: 1, ReceiveTick: 600}}, // 0.6 s minimum
	}
	ba := DirectionInput{
		Name: "B->A", Clock: clk,
		Transmits: []Transmit{{1, 0}},
		Acks:      []Ack{{Seq: 1, ReceiveTick: 500}}, // 0.5 s minimum
	}
	rep := AnalyzeSession(SessionInput{
		AB:         ab,
		BA:         ba,
		RTTWindows: []RTTWindow{{Lower: 0.9, Upper: 1.0}}, // need >= 1.1
	})
	// Individually fine.
	if rep.AB.Samples[0].Quality != QualityExact || rep.BA.Samples[0].Quality != QualityExact {
		t.Fatalf("both directions must remain individually valid")
	}
	if rep.JointlyConsistent {
		t.Fatalf("session must be flagged jointly inconsistent")
	}
	if len(rep.Contradictions) != 1 || rep.Contradictions[0].Kind != "rtt_window" {
		t.Fatalf("want one rtt_window contradiction, got %+v", rep.Contradictions)
	}
	if rep.Contradictions[0].RTT == nil {
		t.Fatalf("contradiction must carry the offending RTT window")
	}

	// A compatible window removes the contradiction.
	rep2 := AnalyzeSession(SessionInput{
		AB:         ab,
		BA:         ba,
		RTTWindows: []RTTWindow{{Lower: 1.1, Upper: 1.3}},
	})
	if !rep2.JointlyConsistent || len(rep2.Contradictions) != 0 {
		t.Fatalf("compatible window must be consistent, got %+v", rep2.Contradictions)
	}
}

// TestMissingBaselineKeepsUncertainty: with no RTT reference and only one
// direction present, the shared offset stays an open upper half-line, so
// absolute OWDs are explicitly not pinned down.
func TestMissingBaselineKeepsUncertainty(t *testing.T) {
	clk := Clock{Width: 32, FreqMin: 1000, FreqMax: 1000}
	ab := DirectionInput{
		Name: "A->B", Clock: clk,
		Transmits: []Transmit{{1, 0}, {2, 100}},
		Acks:      []Ack{{Seq: 1, ReceiveTick: 50}, {Seq: 2, ReceiveTick: 160}},
	}
	rep := AnalyzeSession(SessionInput{AB: ab})
	if rep.OffsetKnown {
		t.Fatalf("offset must remain unknown without a baseline")
	}
	if rep.SharedOffset == nil {
		t.Fatalf("offset interval should still be reported")
	}
	approxEqual(t, "offset upper", rep.SharedOffset.Upper, math.Inf(1), 0)
	if rep.SharedOffset.Lower != -0.05 {
		t.Fatalf("offset lower bound = %v, want -0.05 (from 50-tick OWD)", rep.SharedOffset.Lower)
	}
	if !rep.JointlyConsistent {
		t.Fatalf("a one-sided session cannot be jointly contradictory")
	}
}

// TestTwoSidedOffsetBand: with both directions present the non-negativity
// constraints bound the shared offset on both sides.
func TestTwoSidedOffsetBand(t *testing.T) {
	clk := Clock{Width: 32, FreqMin: 1000, FreqMax: 1000}
	ab := DirectionInput{Name: "AB", Clock: clk,
		Transmits: []Transmit{{Seq: 1, SendTick: 0}}, Acks: []Ack{{Seq: 1, ReceiveTick: 100}}} // span 0.1
	ba := DirectionInput{Name: "BA", Clock: clk,
		Transmits: []Transmit{{Seq: 1, SendTick: 0}}, Acks: []Ack{{Seq: 1, ReceiveTick: 200}}} // span 0.2
	rep := AnalyzeSession(SessionInput{AB: ab, BA: ba})
	if !rep.OffsetKnown {
		t.Fatalf("offset should be bounded both sides, got %+v", rep.SharedOffset)
	}
	// C >= -0.1 (AB non-negative), C <= 0.2 (BA non-negative).
	assertIV(t, "offset", rep.SharedOffset, -0.1, 0.2, 1e-12)
}

// TestInterleavedEverything: wraps, retransmissions, a grouped ack, a missing
// probe and a path change all occur together in both clock domains.
func TestInterleavedEverything(t *testing.T) {
	const width uint = 6
	clkA := Clock{Width: width, FreqMin: 990, FreqMax: 1010}
	clkB := Clock{Width: width, FreqMin: 1990, FreqMax: 2010}

	// A side: 8 probes, send every 40 ticks (wraps the 64-mod counter).
	var txA []Transmit
	for i := uint64(0); i < 8; i++ {
		txA = append(txA, Transmit{Seq: i + 1, SendTick: raw(i*40, width)})
	}
	ackA := []Ack{
		// seq1 retransmitted: recv at +20 then +30 ticks.
		{Seq: 1, ReceiveTick: raw(20, width), RetransmitID: 1},
		{Seq: 1, ReceiveTick: raw(30, width), RetransmitID: 2},
		{Seq: 2, ReceiveTick: raw(40+25, width)},
		// seq3 missing.
		{Seq: 4, ReceiveTick: raw(120+22, width)},
	}
	// seq5..6 confirmed as a group, envelope around their receives.
	grpA := []GroupAck{{FirstSeq: 5, LastSeq: 6, LoTick: raw(170, width), HiTick: raw(210, width)}}
	ackA = append(ackA,
		Ack{Seq: 7, ReceiveTick: raw(240+90, width)},
		Ack{Seq: 8, ReceiveTick: raw(280+95, width)},
	)
	ab := DirectionInput{
		Name: "A->B", Clock: clkA, Transmits: txA, Acks: ackA, GroupAcks: grpA,
		PathChanges: []PathChange{{AtSeq: 7}},
	}

	// B side: independent wrap cadence (spacing 30 ticks).
	var txB []Transmit
	for i := uint64(0); i < 8; i++ {
		txB = append(txB, Transmit{Seq: i + 1, SendTick: raw(7+i*30, width)})
	}
	ackB := []Ack{
		{Seq: 1, ReceiveTick: raw(7+15, width)},
		{Seq: 2, ReceiveTick: raw(37+40, width), RetransmitID: 1},
		{Seq: 2, ReceiveTick: raw(37+55, width), RetransmitID: 2},
		{Seq: 3, ReceiveTick: raw(67+18, width)},
		{Seq: 4, ReceiveTick: raw(97+12, width)},
		{Seq: 5, ReceiveTick: raw(127+33, width)},
		{Seq: 6, ReceiveTick: raw(157+28, width)},
		// seq7 missing
		{Seq: 8, ReceiveTick: raw(217+60, width)},
	}
	ba := DirectionInput{Name: "B->A", Clock: clkB, Transmits: txB, Acks: ackB}

	rep := AnalyzeSession(SessionInput{
		AB: ab, BA: ba,
		RTTWindows: []RTTWindow{{Lower: 0.001, Upper: 5.0}},
	})
	if errs := append(rep.AB.AnyError, rep.BA.AnyError...); len(errs) != 0 {
		t.Fatalf("unexpected structural errors: %v", errs)
	}

	// A-side expectations.
	aSamples := rep.AB.Samples
	if aSamples[0].Quality != QualityAmbiguous || aSamples[2].Quality != QualityMissing {
		t.Fatalf("A seq1 ambiguous, seq3 missing; got %q %q",
			aSamples[0].Quality, aSamples[2].Quality)
	}
	if aSamples[4].Quality != QualityAmbiguous || aSamples[5].Quality != QualityAmbiguous {
		t.Fatalf("grouped members must be ambiguous: %q %q",
			aSamples[4].Quality, aSamples[5].Quality)
	}
	// Path change splits A into two segments with separate baselines.
	if len(rep.AB.Segments) != 2 {
		t.Fatalf("want 2 A segments, got %d", len(rep.AB.Segments))
	}
	if rep.AB.Segments[0].Baseline == nil || rep.AB.Segments[1].Baseline == nil {
		t.Fatalf("both path segments need their own baseline")
	}
	// Segment 0 contains seqs 1..6 and has the missing seq3 breaking one pair.
	var usable, unusable int
	for _, p := range rep.AB.Segments[0].Pairs {
		if p.Usable {
			usable++
		} else {
			unusable++
			if p.Reason != "missing_sample" {
				t.Fatalf("unexpected unusable reason %q", p.Reason)
			}
		}
	}
	if usable == 0 {
		t.Fatalf("segment 0 must still contain usable adjacent pairs")
	}
	if unusable == 0 {
		t.Fatalf("pairs touching missing seq3 must be unusable")
	}

	// All OWD intervals stay non-negative and internally ordered.
	for _, d := range []DirectionResult{rep.AB, rep.BA} {
		for _, s := range d.Samples {
			if s.OWD != nil && (s.OWD.Lower < 0 || s.OWD.Upper < s.OWD.Lower) {
				t.Fatalf("invalid OWD interval seq %d: %+v", s.Seq, s.OWD)
			}
		}
	}
	// No physical contradiction given the generous RTT window.
	if !rep.JointlyConsistent {
		t.Fatalf("interleaved session should stay jointly consistent: %+v", rep.Contradictions)
	}
	if !rep.OffsetKnown {
		t.Fatalf("both directions present, offset should be bounded: %+v", rep.SharedOffset)
	}
}

// TestStructuralValidation covers invalid clocks, unknown acks and group
// ranges without members; analysis degrades gracefully instead of panicking.
func TestStructuralValidation(t *testing.T) {
	bad := analyzeDirection(DirectionInput{
		Name:  "bad",
		Clock: Clock{Width: 0, FreqMin: 1, FreqMax: 2},
	})
	if len(bad.AnyError) == 0 {
		t.Fatalf("invalid clock must report an error")
	}
	in := DirectionInput{
		Name:      "x",
		Clock:     Clock{Width: 8, FreqMin: 10, FreqMax: 10},
		Transmits: []Transmit{{1, 0}},
		Acks:      []Ack{{Seq: 99, ReceiveTick: 5}},
		GroupAcks: []GroupAck{{FirstSeq: 10, LastSeq: 11, LoTick: 1, HiTick: 2}},
	}
	res := analyzeDirection(in)
	if len(res.AnyError) < 2 {
		t.Fatalf("unknown ack and empty group must both be reported: %v", res.AnyError)
	}
	if res.Samples[0].Quality != QualityMissing {
		t.Fatalf("seq1 must stay missing")
	}
	// Inverted group range.
	r2 := analyzeDirection(DirectionInput{
		Name:      "y",
		Clock:     Clock{Width: 8, FreqMin: 10, FreqMax: 10},
		Transmits: []Transmit{{1, 0}},
		GroupAcks: []GroupAck{{FirstSeq: 5, LastSeq: 2, LoTick: 1, HiTick: 2}},
	})
	if len(r2.AnyError) == 0 {
		t.Fatalf("inverted group range must be reported")
	}
}
