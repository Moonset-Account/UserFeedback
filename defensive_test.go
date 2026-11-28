package owdmeasure

import "testing"

// TestDefensivePaths exercises structural error branches that normal traffic
// never reaches: empty input, duplicate/backtracking transmits, width-64
// group-tick failures, early change points and bad RTT windows.
func TestDefensivePaths(t *testing.T) {
	// Empty direction: no samples, no segments, no crash.
	empty := analyzeDirection(DirectionInput{
		Name:  "empty",
		Clock: Clock{Width: 8, FreqMin: 10, FreqMax: 10},
	})
	if len(empty.Samples) != 0 || len(empty.Segments) != 0 {
		t.Fatalf("empty input must yield no output: %+v", empty)
	}
	// Empty session likewise resolves nothing without inventing an offset.
	rep := AnalyzeSession(SessionInput{})
	if rep.SharedOffset != nil || rep.OffsetKnown || !rep.JointlyConsistent {
		t.Fatalf("empty session must stay fully unresolved")
	}

	clk64 := Clock{Width: 64, FreqMin: 1000, FreqMax: 1000}

	// Duplicate transmit is ignored.
	dup := analyzeDirection(DirectionInput{
		Name:      "dup",
		Clock:     clk64,
		Transmits: []Transmit{{Seq: 1, SendTick: 0}, {Seq: 1, SendTick: 5}},
		Acks:      []Ack{{Seq: 1, ReceiveTick: 10}},
	})
	if len(dup.AnyError) == 0 || len(dup.Samples) != 1 {
		t.Fatalf("duplicate transmit must error and keep one sample: %+v", dup)
	}

	// Width-64 send tick backtrack.
	back := analyzeDirection(DirectionInput{
		Name:      "back",
		Clock:     clk64,
		Transmits: []Transmit{{Seq: 1, SendTick: 100}, {Seq: 2, SendTick: 50}},
	})
	if len(back.AnyError) == 0 {
		t.Fatalf("64-bit send backtrack must be reported")
	}

	// Width-64 group ack whose lo tick precedes the member send.
	badLo := analyzeDirection(DirectionInput{
		Name:      "badlo",
		Clock:     clk64,
		Transmits: []Transmit{{Seq: 1, SendTick: 1000}},
		GroupAcks: []GroupAck{{FirstSeq: 1, LastSeq: 1, LoTick: 900, HiTick: 1100}},
	})
	if len(badLo.AnyError) == 0 || badLo.Samples[0].Quality != QualityMissing {
		t.Fatalf("invalid group lo must be reported and leave sample missing: %+v", badLo)
	}

	// Width-64 group ack whose hi tick precedes its (unwrapped) lo tick.
	badHi := analyzeDirection(DirectionInput{
		Name:      "badhi",
		Clock:     clk64,
		Transmits: []Transmit{{Seq: 1, SendTick: 1000}},
		GroupAcks: []GroupAck{{FirstSeq: 1, LastSeq: 1, LoTick: 1200, HiTick: 1100}},
	})
	if len(badHi.AnyError) == 0 {
		t.Fatalf("group hi before lo must be reported")
	}

	// Change point before the first probe: it must not create an empty
	// leading segment.
	early := analyzeDirection(DirectionInput{
		Name:        "early",
		Clock:       clk64,
		Transmits:   []Transmit{{Seq: 5, SendTick: 0}, {Seq: 6, SendTick: 100}},
		Acks:        []Ack{{Seq: 5, ReceiveTick: 10}, {Seq: 6, ReceiveTick: 110}},
		PathChanges: []PathChange{{AtSeq: 1}},
	})
	if len(early.Segments) != 1 || early.Segments[0].StartSeq != 5 {
		t.Fatalf("early change point must be absorbed, got %+v", early.Segments)
	}
	if early.Samples[0].PathIndex != 1 {
		t.Fatalf("probes after the early change still belong to path index 1")
	}

	// Malformed RTT windows are ignored rather than triggering contradictions.
	good := DirectionInput{
		Name:      "g",
		Clock:     clk64,
		Transmits: []Transmit{{Seq: 1, SendTick: 0}},
		Acks:      []Ack{{Seq: 1, ReceiveTick: 100}},
	}
	rep2 := AnalyzeSession(SessionInput{
		AB:         good,
		BA:         good,
		RTTWindows: []RTTWindow{{Lower: -1, Upper: 1}, {Lower: 5, Upper: 2}},
	})
	if !rep2.JointlyConsistent || len(rep2.Contradictions) != 0 {
		t.Fatalf("invalid RTT windows must be ignored: %+v", rep2.Contradictions)
	}
}
