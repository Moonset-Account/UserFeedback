package owdmeasure

import (
	"math"
	"testing"
)

// TestWidth64NoWrap: a full-width counter cannot disambiguate wraps; an
// earlier raw value after a later reference is rejected rather than guessed.
func TestWidth64NoWrap(t *testing.T) {
	clk := Clock{Width: 64, FreqMin: 1000, FreqMax: 1000}
	in := DirectionInput{
		Name:      "w64",
		Clock:     clk,
		Transmits: []Transmit{{Seq: 1, SendTick: 1_000_000}, {Seq: 2, SendTick: 1_000_100}},
		Acks:      []Ack{{Seq: 1, ReceiveTick: 1_000_050}, {Seq: 2, ReceiveTick: 999_999}},
	}
	res := analyzeDirection(in)
	// seq1 normal.
	if res.Samples[0].Quality != QualityExact {
		t.Fatalf("seq1 should be exact, got %q", res.Samples[0].Quality)
	}
	// seq2 ack backtracks: rejected, sample missing, error recorded.
	if res.Samples[1].Quality != QualityMissing {
		t.Fatalf("backtracking 64-bit ack must leave seq2 missing, got %q", res.Samples[1].Quality)
	}
	if len(res.AnyError) == 0 {
		t.Fatalf("backtrack must produce a structural error")
	}
}

// TestWidth1Counter: the narrowest possible counter wraps on every tick.
func TestWidth1Counter(t *testing.T) {
	clk := Clock{Width: 1, FreqMin: 10, FreqMax: 10}
	// Absolute sends 0,2,4 and receives 1,3,5 -> raw alternates 0,1.
	in := DirectionInput{
		Name:  "w1",
		Clock: clk,
		Transmits: []Transmit{
			{Seq: 1, SendTick: raw(0, 1)},
			{Seq: 2, SendTick: raw(2, 1)},
			{Seq: 3, SendTick: raw(4, 1)},
		},
		Acks: []Ack{
			{Seq: 1, ReceiveTick: raw(1, 1)},
			{Seq: 2, ReceiveTick: raw(3, 1)},
			{Seq: 3, ReceiveTick: raw(5, 1)},
		},
	}
	res := analyzeDirection(in)
	if len(res.AnyError) != 0 {
		t.Fatalf("unexpected errors: %v", res.AnyError)
	}
	// Every true span is one tick => 0.1 s at 10 Hz.
	for _, s := range res.Samples {
		assertIV(t, "width1 owd", s.OWD, 0.1, 0.1, 1e-12)
	}
}

// TestWrapNearOverflow: a 32-bit counter crosses the 2^32 boundary between
// send and receive; subtraction must use unwrapped absolute ticks.
func TestWrapNearOverflow(t *testing.T) {
	const width uint = 32
	clk := Clock{Width: width, FreqMin: 1000, FreqMax: 1000}
	mod := uint64(1) << width
	sendAbs := mod - 30
	recvAbs := mod + 25 // wraps to 25
	in := DirectionInput{
		Name:      "overflow",
		Clock:     clk,
		Transmits: []Transmit{{Seq: 1, SendTick: raw(sendAbs, width)}},
		Acks:      []Ack{{Seq: 1, ReceiveTick: raw(recvAbs, width)}},
	}
	res := analyzeDirection(in)
	if len(res.AnyError) != 0 {
		t.Fatalf("unexpected errors: %v", res.AnyError)
	}
	// True span 55 ticks = 0.055 s.
	assertIV(t, "overflow owd", res.Samples[0].OWD, 0.055, 0.055, 1e-12)
}

// TestMultiplePathChanges: three segments, each with an independent baseline;
// a change point above the last probe yields no phantom segment.
func TestMultiplePathChanges(t *testing.T) {
	clk := Clock{Width: 16, FreqMin: 1000, FreqMax: 1000}
	in := DirectionInput{
		Name:  "multi",
		Clock: clk,
		Transmits: []Transmit{
			{Seq: 1, SendTick: 0}, {Seq: 2, SendTick: 100},
			{Seq: 3, SendTick: 200}, {Seq: 4, SendTick: 300},
			{Seq: 5, SendTick: 400}, {Seq: 6, SendTick: 500},
		},
		// OWDs: 5, 8 (path 0); 40, 42 (path 1); 90 (path 2).
		Acks: []Ack{
			{Seq: 1, ReceiveTick: 5}, {Seq: 2, ReceiveTick: 108},
			{Seq: 3, ReceiveTick: 240}, {Seq: 4, ReceiveTick: 342},
			{Seq: 5, ReceiveTick: 490},
			// seq6 missing
		},
		PathChanges: []PathChange{{AtSeq: 3}, {AtSeq: 5}, {AtSeq: 99}},
	}
	res := analyzeDirection(in)
	if len(res.Segments) != 3 {
		t.Fatalf("want 3 real segments, got %d: %+v", len(res.Segments), res.Segments)
	}
	assertIV(t, "base0", res.Segments[0].Baseline, 0.005, 0.005, 1e-12)
	assertIV(t, "base1", res.Segments[1].Baseline, 0.040, 0.040, 1e-12)
	assertIV(t, "base2", res.Segments[2].Baseline, 0.090, 0.090, 1e-12)
	if res.Segments[2].EndSeq != math.MaxUint64 {
		t.Fatalf("last segment must be open ended")
	}
	// Last segment has only one confirmed sample: baseline exists but no
	// usable adjacent pair (the seq5->seq6 pair exists, flagged unusable).
	if res.Segments[2].Usable {
		t.Fatalf("single confirmed sample cannot make a segment usable")
	}
	if len(res.Segments[2].Pairs) != 1 || res.Segments[2].Pairs[0].Reason != "missing_sample" {
		t.Fatalf("expect one missing_sample pair, got %+v", res.Segments[2].Pairs)
	}
	if !res.Segments[0].Usable || !res.Segments[1].Usable {
		t.Fatalf("two-sample segments must be usable")
	}
}

// TestNoReplies: baseline and offset stay unresolved, and uncertainty is
// preserved rather than fabricated.
func TestNoReplies(t *testing.T) {
	clk := Clock{Width: 8, FreqMin: 100, FreqMax: 110}
	ab := DirectionInput{
		Name:      "silent",
		Clock:     clk,
		Transmits: []Transmit{{Seq: 1, SendTick: 0}, {Seq: 2, SendTick: 10}},
	}
	res := analyzeDirection(ab)
	for _, s := range res.Samples {
		if s.Quality != QualityMissing || s.OWD != nil {
			t.Fatalf("all samples must be missing: %+v", s)
		}
	}
	if res.Segments[0].Baseline != nil || res.Segments[0].Usable {
		t.Fatalf("no baseline or usability without replies")
	}
	rep := AnalyzeSession(SessionInput{AB: ab})
	if rep.SharedOffset != nil || rep.OffsetKnown {
		t.Fatalf("offset must be entirely unresolved without any sample")
	}
	if !rep.JointlyConsistent {
		t.Fatalf("no evidence means no contradiction")
	}
}

// TestRetransmitThenGroupCombine: both evidence kinds widen the same sample
// and both ambiguity sources are reported.
func TestRetransmitThenGroupCombine(t *testing.T) {
	clk := Clock{Width: 16, FreqMin: 1000, FreqMax: 1000}
	in := DirectionInput{
		Name:      "combo",
		Clock:     clk,
		Transmits: []Transmit{{Seq: 1, SendTick: 1000}},
		Acks: []Ack{
			{Seq: 1, ReceiveTick: 1080, RetransmitID: 1},
			{Seq: 1, ReceiveTick: 1090, RetransmitID: 2},
		},
		GroupAcks: []GroupAck{{FirstSeq: 1, LastSeq: 1, LoTick: 1070, HiTick: 1120}},
	}
	res := analyzeDirection(in)
	s := res.Samples[0]
	if s.Quality != QualityAmbiguous {
		t.Fatalf("want ambiguous, got %q", s.Quality)
	}
	has := map[string]bool{}
	for _, src := range s.AmbiguitySources {
		has[src] = true
	}
	if !has["retransmit"] || !has["group_ack"] {
		t.Fatalf("want both sources, got %v", s.AmbiguitySources)
	}
	// Envelope [1070,1120] intersects retransmit span [1080,1090] -> the
	// union bound is the widest consistent receive interval [1070,1120].
	assertIV(t, "combined owd", s.OWD, 0.070, 0.120, 1e-12)
}

// TestInvalidFrequencyRange is rejected at the clock validation boundary.
func TestInvalidFrequencyRange(t *testing.T) {
	res := analyzeDirection(DirectionInput{
		Name:  "badfreq",
		Clock: Clock{Width: 8, FreqMin: 100, FreqMax: 50},
	})
	if len(res.AnyError) == 0 {
		t.Fatalf("inverted frequency range must be rejected")
	}
	res2 := analyzeDirection(DirectionInput{
		Name:  "zerofreq",
		Clock: Clock{Width: 8, FreqMin: 0, FreqMax: 0},
	})
	if len(res2.AnyError) == 0 {
		t.Fatalf("zero frequency must be rejected")
	}
}
