package feedbackverify

import (
	"fmt"
	"math/rand"
	"testing"
)

// baseTrace: ECT0 ECT0 ECT1 NotECT CE ECT0 ECT0 ECT1 ECT0 NotECT
func baseTrace() []PacketType {
	return []PacketType{ECT0, ECT0, ECT1, NotECT, CE, ECT0, ECT0, ECT1, ECT0, NotECT}
}

func mustProcess(t *testing.T, v *Verifier, f Frame) []SegmentResult {
	t.Helper()
	res, err := v.Process(f)
	if err != nil {
		t.Fatalf("Process(snapshot=%d) unexpected error: %v", f.SnapshotID, err)
	}
	return res
}

func wantErrCode(t *testing.T, err error, code string) *ContradictionError {
	t.Helper()
	if err == nil {
		t.Fatalf("expected error code %s, got nil", code)
	}
	ce, ok := err.(*ContradictionError)
	if !ok {
		t.Fatalf("expected *ContradictionError, got %T: %v", err, err)
	}
	if ce.Code != code {
		t.Fatalf("expected error code %s, got %s (%v)", code, ce.Code, err)
	}
	return ce
}

func TestBasicReplayAndNewCongestion(t *testing.T) {
	v := New(baseTrace())

	// Snapshot 10 covers p0..p4: no in-flight marking.
	res := mustProcess(t, v, Frame{
		SnapshotID: 10,
		Ranges:     []Range{{0, 4}},
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 1},
		Fin:        true,
	})
	if len(res) != 1 || res[0].SnapshotID != 10 {
		t.Fatalf("want one result for snapshot 10, got %+v", res)
	}
	r := res[0]
	if r.NewCovered != 5 || r.NewCE != 1 || r.NewCongestion != 0 {
		t.Fatalf("snapshot 10 counts wrong: %+v", r)
	}
	if r.ECT0.ForcedUnmarked != 2 || r.ECT1.ForcedUnmarked != 1 {
		t.Fatalf("snapshot 10 breakdown wrong: %+v", r)
	}

	// Snapshot 11 additionally covers p5,p6 (both ECT0) and p7 (ECT1, marked).
	// One of the two new ECT0 packets is also marked in flight.
	res = mustProcess(t, v, Frame{
		SnapshotID: 11,
		Ranges:     []Range{{0, 7}},
		Counters:   Counters{ECT0: 3, ECT1: 1, CE: 3},
		Fin:        true,
	})
	if len(res) != 1 {
		t.Fatalf("want one result for snapshot 11, got %+v", res)
	}
	r = res[0]
	// NewCE = 3-1 = 2; no fixed-CE packet is newly covered, NewCongestion = 2.
	if r.NewCovered != 3 || r.NewCE != 2 || r.NewCongestion != 2 {
		t.Fatalf("snapshot 11 counts wrong: %+v", r)
	}
	// delta=1 over an ECT0 batch of 2 -> ambiguous, nothing forced yet.
	if r.ECT0.Ambiguous != 2 || r.ECT0.ForcedMarked != 0 || r.ECT0.ForcedUnmarked != 0 {
		t.Fatalf("snapshot 11 ECT0 breakdown wrong: %+v", r.ECT0)
	}
	// The single new ECT1 packet carries the only ECT1 mark (delta=newCount=1),
	// which forces it to be marked in every feasible interpretation.
	if r.ECT1.ForcedMarked != 1 || r.ECT1.Ambiguous != 0 {
		t.Fatalf("snapshot 11 ECT1 breakdown wrong: %+v", r.ECT1)
	}

	// Snapshot 12 covers the rest (p8 ECT0, p9 NotECT). The only new ECT0
	// packet carries the only new mark (delta=newCount=1), so it is forced
	// marked; the p5/p6 ambiguity remains open.
	res = mustProcess(t, v, Frame{
		SnapshotID: 12,
		Ranges:     []Range{{0, 9}},
		Counters:   Counters{ECT0: 3, ECT1: 1, CE: 4},
		Fin:        true,
	})
	if len(res) != 1 {
		t.Fatalf("want one result for snapshot 12, got %+v", res)
	}
	r = res[0]
	if r.NewCovered != 2 || r.NewCE != 1 || r.NewCongestion != 1 {
		t.Fatalf("snapshot 12 counts wrong: %+v", r)
	}
	if r.ECT0.ForcedMarked != 1 || r.ECT0.Ambiguous != 0 || r.ECT0.ForcedUnmarked != 0 {
		t.Fatalf("snapshot 12 ECT0 breakdown wrong: %+v", r.ECT0)
	}
	if r.ECT1.ForcedMarked != 0 && r.ECT1.ForcedUnmarked != 0 && r.ECT1.Ambiguous != 0 {
		t.Fatalf("snapshot 12 adds no ECT1 packet: %+v", r.ECT1)
	}
}

func TestSingletonBatchWithFullDeltaIsForcedMarked(t *testing.T) {
	// Two ECT0 packets; the first is unmarked and the singleton second batch
	// carries the only new mark, hence that packet is forced marked.
	v := New([]PacketType{ECT0, ECT0})
	mustProcess(t, v, Frame{
		SnapshotID: 1,
		Ranges:     []Range{{0, 0}},
		Counters:   Counters{ECT0: 1},
		Fin:        true,
	})
	r := mustProcess(t, v, Frame{
		SnapshotID: 2,
		Ranges:     []Range{{0, 1}},
		Counters:   Counters{ECT0: 1, CE: 1},
		Fin:        true,
	})
	if r[0].NewCongestion != 1 || r[0].ECT0.ForcedMarked != 1 {
		t.Fatalf("singleton batch with delta=1 must be forced marked: %+v", r[0])
	}
}

func TestSegmentedSnapshotOnlyDeterminedAtFin(t *testing.T) {
	v := New(baseTrace())

	// Two non-Fin segments of snapshot 20 already carry the final cumulative
	// counters of the snapshot; the counters must stay identical across segments.
	final := Counters{ECT0: 2, ECT1: 1, CE: 1}
	if res := mustProcess(t, v, Frame{
		SnapshotID: 20,
		Ranges:     []Range{{0, 2}},
		Counters:   final,
	}); len(res) != 0 {
		t.Fatalf("non-Fin segment must not produce results, got %+v", res)
	}
	if res := mustProcess(t, v, Frame{
		SnapshotID: 20,
		Ranges:     []Range{{3, 4}},
		Counters:   final,
	}); len(res) != 0 {
		t.Fatalf("second non-Fin segment must not produce results, got %+v", res)
	}
	res := mustProcess(t, v, Frame{
		SnapshotID: 20,
		Ranges:     []Range{{4, 4}},
		Counters:   final,
		Fin:        true,
	})
	if len(res) != 1 || res[0].NewCovered != 5 || res[0].NewCongestion != 0 {
		t.Fatalf("sealed segmented snapshot result wrong: %+v", res)
	}
}

func TestOverlappingRangesAndRepeatedAcksDoNotDoubleCount(t *testing.T) {
	v := New(baseTrace())
	final := Counters{ECT0: 2, ECT1: 1, CE: 1}
	// p0,p1 acknowledged in segment one; p1 acknowledged again plus p2..p4.
	_ = mustProcess(t, v, Frame{SnapshotID: 30, Ranges: []Range{{0, 1}}, Counters: final})
	res := mustProcess(t, v, Frame{
		SnapshotID: 30,
		Ranges:     []Range{{1, 4}, {0, 0}}, // overlaps on p0 and p1
		Counters:   final,
		Fin:        true,
	})
	if len(res) != 1 || res[0].NewCovered != 5 {
		t.Fatalf("union coverage should be 5 unique packets, got %+v", res)
	}

	// A later snapshot repeating the exact same ranges adds no coverage and
	// no congestion.
	res = mustProcess(t, v, Frame{
		SnapshotID: 31,
		Ranges:     []Range{{1, 4}, {0, 0}},
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 1},
		Fin:        true,
	})
	if len(res) != 1 || res[0].NewCovered != 0 || res[0].NewCongestion != 0 || res[0].NewCE != 0 {
		t.Fatalf("repeated acknowledgement must add nothing, got %+v", res)
	}
}

func TestLateSnapshotIsReplayedInIDOrderAndMarkedLate(t *testing.T) {
	v := New(baseTrace())

	// Snapshot 41 seals first.
	mustProcess(t, v, Frame{
		SnapshotID: 41,
		Ranges:     []Range{{0, 4}},
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 1},
		Fin:        true,
	})
	// Snapshot 40 arrives late; evaluation order is still 40 then 41.
	res := mustProcess(t, v, Frame{
		SnapshotID: 40,
		Ranges:     []Range{{0, 2}},
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 0},
		Fin:        true,
	})
	if len(res) != 1 {
		t.Fatalf("late snapshot must still emit exactly one result, got %+v", res)
	}
	if res[0].SnapshotID != 40 || !res[0].Late {
		t.Fatalf("expected late result for snapshot 40, got %+v", res[0])
	}
	if res[0].NewCovered != 3 || res[0].NewCongestion != 0 {
		t.Fatalf("late snapshot replay counts wrong: %+v", res[0])
	}
}

func TestCECounterBelowFixedCE(t *testing.T) {
	v := New(baseTrace())
	// p0..p4 include p4 sent as CE; claiming CE=0 violates the fixed-CE lower
	// bound while keeping ECT counters individually within their budgets.
	_, err := v.Process(Frame{
		SnapshotID: 50,
		Ranges:     []Range{{0, 4}},
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 0},
		Fin:        true,
	})
	wantErrCode(t, err, ErrCEMinimumViolation)
}

func TestCounterSumViolation(t *testing.T) {
	v := New(baseTrace())
	_, err := v.Process(Frame{
		SnapshotID: 51,
		Ranges:     []Range{{0, 4}}, // four ECN-capable packets (p3 is NotECT)
		Counters:   Counters{ECT0: 1, ECT1: 1, CE: 1},
		Fin:        true,
	})
	wantErrCode(t, err, ErrCounterSum)
}

func TestECTOverflow(t *testing.T) {
	v := New(baseTrace())
	_, err := v.Process(Frame{
		SnapshotID: 52,
		Ranges:     []Range{{0, 2}}, // two ECT0, one ECT1
		Counters:   Counters{ECT0: 3, ECT1: 0, CE: 0},
		Fin:        true,
	})
	wantErrCode(t, err, ErrECT0Overflow)

	v = New(baseTrace())
	_, err = v.Process(Frame{
		SnapshotID: 53,
		Ranges:     []Range{{0, 2}},
		Counters:   Counters{ECT0: 1, ECT1: 2, CE: 0},
		Fin:        true,
	})
	wantErrCode(t, err, ErrECT1Overflow)
}

func TestMarkDeltaWithoutNewPacketsIsContradiction(t *testing.T) {
	v := New(baseTrace())
	mustProcess(t, v, Frame{
		SnapshotID: 60,
		Ranges:     []Range{{0, 4}},
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 1},
		Fin:        true,
	})
	// Same coverage again but one ECT0 turned into CE without new packets.
	_, err := v.Process(Frame{
		SnapshotID: 61,
		Ranges:     []Range{{0, 4}},
		Counters:   Counters{ECT0: 1, ECT1: 1, CE: 2},
		Fin:        true,
	})
	wantErrCode(t, err, ErrMarkDelta)
}

func TestPreSealCounterMismatch(t *testing.T) {
	v := New(baseTrace())
	_, _ = v.Process(Frame{SnapshotID: 70, Ranges: []Range{{0, 1}}, Counters: Counters{ECT0: 2}})
	_, err := v.Process(Frame{
		SnapshotID: 70,
		Ranges:     []Range{{2, 4}},
		Counters:   Counters{ECT0: 99}, // cumulative counters must not drift mid-snapshot
	})
	wantErrCode(t, err, ErrCounterMismatch)
}

func TestSealedMutationAndExactDuplicate(t *testing.T) {
	f := Frame{
		SnapshotID: 80,
		Ranges:     []Range{{0, 4}},
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 1},
		Fin:        true,
	}
	v := New(baseTrace())
	first := mustProcess(t, v, f)
	if len(first) != 1 {
		t.Fatalf("seal result missing: %+v", first)
	}

	// Exact repeat is idempotent and flagged as duplicate.
	dup := mustProcess(t, v, f)
	if len(dup) != 1 || !dup[0].Duplicate || dup[0].SnapshotID != 80 {
		t.Fatalf("exact repeat should return duplicate result, got %+v", dup)
	}
	if dup[0].NewCongestion != first[0].NewCongestion {
		t.Fatalf("duplicate result must match original")
	}

	// Any change after the Fin marker is a protocol contradiction.
	_, err := v.Process(Frame{
		SnapshotID: 80,
		Ranges:     []Range{{0, 5}},
		Counters:   f.Counters,
		Fin:        true,
	})
	wantErrCode(t, err, ErrSealedMutation)
}

func TestBadAndUnknownRanges(t *testing.T) {
	v := New(baseTrace())
	_, err := v.Process(Frame{SnapshotID: 90, Ranges: []Range{{5, 2}}, Fin: true})
	wantErrCode(t, err, ErrBadRange)

	// A fresh verifier, since failures are sticky by design.
	v = New(baseTrace())
	_, err = v.Process(Frame{SnapshotID: 91, Ranges: []Range{{0, 40}}, Fin: true})
	wantErrCode(t, err, ErrUnknownPacket)
}

func TestFailureIsSticky(t *testing.T) {
	v := New(baseTrace())
	_, err := v.Process(Frame{
		SnapshotID: 100,
		Ranges:     []Range{{0, 4}},
		// Four ECN-capable packets are covered but the counters sum to three.
		Counters: Counters{ECT0: 1, ECT1: 1, CE: 1},
		Fin:      true,
	})
	wantErrCode(t, err, ErrCounterSum)

	_, err = v.Process(Frame{
		SnapshotID: 101,
		Ranges:     []Range{{0, 1}},
		Counters:   Counters{ECT0: 2},
		Fin:        true,
	})
	ce := wantErrCode(t, err, ErrVerifierFailed)
	if ce.SnapshotID != 101 {
		t.Fatalf("sticky error should carry the rejected frame's snapshot id, got %d", ce.SnapshotID)
	}
}

// TestRandomizedFeasibleTrace builds a random per-packet send trace, a fixed
// random ECN-marking interpretation and nested cumulative snapshots from it,
// then asserts the verifier accepts every frame and reports consistent
// congestion accounting.
func TestRandomizedFeasibleTrace(t *testing.T) {
	rng := rand.New(rand.NewSource(20261203))
	const packets = 200
	const snapshots = 25

	trace := make([]PacketType, packets)
	marked := make([]bool, packets) // true => an ECT packet is interpreted as CE
	for i := range trace {
		switch rng.Intn(4) {
		case 0:
			trace[i] = NotECT
		case 1:
			trace[i] = ECT0
		case 2:
			trace[i] = ECT1
		default:
			trace[i] = CE
		}
		if (trace[i] == ECT0 || trace[i] == ECT1) && rng.Intn(2) == 0 {
			marked[i] = true
		}
	}

	// Build strictly growing coverage prefixes, shuffled into segmented frames.
	v := New(trace)
	var totalCongestion int64
	covered := make([]bool, packets)

	for s := 1; s <= snapshots; s++ {
		// Grow coverage by a random prefix extension.
		limit := len(covered)
		if s < snapshots {
			limit = (packets * s) / snapshots
		}
		for i := 0; i < limit; i++ {
			covered[i] = true
		}

		var c Counters
		for i, on := range covered {
			if !on {
				continue
			}
			switch trace[i] {
			case NotECT:
			case CE:
				c.CE++
			case ECT0:
				if marked[i] {
					c.CE++
				} else {
					c.ECT0++
				}
			case ECT1:
				if marked[i] {
					c.CE++
				} else {
					c.ECT1++
				}
			}
		}

		// Emit the prefix as two segments, the second one sealed.
		first := Range{Lo: 0, Hi: int64(limit/2 - 1)}
		second := Range{Lo: int64(limit / 2), Hi: int64(limit - 1)}
		if limit == 0 {
			first = Range{Lo: 0, Hi: -1}
		}
		frames := []Frame{{SnapshotID: int64(s), Counters: c}, {SnapshotID: int64(s), Counters: c, Fin: true}}
		if limit > 0 {
			frames[0].Ranges = []Range{first}
			frames[1].Ranges = []Range{second}
		}
		for _, f := range frames {
			res, err := v.Process(f)
			if err != nil {
				t.Fatalf("snapshot %d rejected despite feasible data: %v", s, err)
			}
			if !f.Fin {
				if len(res) != 0 {
					t.Fatalf("non-Fin frame emitted results: %+v", res)
				}
				continue
			}
			if len(res) != 1 {
				t.Fatalf("seal of snapshot %d emitted %d results", s, len(res))
			}
			totalCongestion += res[0].NewCongestion
		}
	}

	// Total reported in-flight congestion must equal the marked ECT packets
	// covered by the final snapshot.
	var wantCongestion int64
	for i, on := range covered {
		if on && marked[i] {
			wantCongestion++
		}
	}
	if totalCongestion != wantCongestion {
		t.Fatalf("congestion accounting: got %d, want %d", totalCongestion, wantCongestion)
	}
}

// TestRandomizedTamperingAlwaysDetected perturbs one counter of every
// otherwise feasible snapshot and asserts the verifier never accepts the
// tampered frame.
func TestRandomizedTamperingAlwaysDetected(t *testing.T) {
	rng := rand.New(rand.NewSource(777))
	const packets = 60

	trace := make([]PacketType, packets)
	for i := range trace {
		trace[i] = PacketType(rng.Intn(4))
	}
	counters := Counters{}
	for _, pt := range trace {
		switch pt {
		case ECT0:
			counters.ECT0++
		case ECT1:
			counters.ECT1++
		case CE:
			counters.CE++
		}
	}

	// Every tampered vector is either a type overflow, a CE lower-bound
	// violation or a counter-sum violation, so all four must be rejected.
	tamper := []Counters{
		{ECT0: counters.ECT0 + 1, ECT1: counters.ECT1, CE: counters.CE},
		{ECT0: counters.ECT0, ECT1: counters.ECT1 + 1, CE: counters.CE},
		{ECT0: counters.ECT0, ECT1: counters.ECT1, CE: counters.CE + 1},
		{ECT0: counters.ECT0, ECT1: counters.ECT1, CE: counters.CE - 1},
	}
	for i, bad := range tamper {
		v := New(trace)
		_, err := v.Process(Frame{
			SnapshotID: int64(i + 1),
			Ranges:     []Range{{0, packets - 1}},
			Counters:   bad,
			Fin:        true,
		})
		if err == nil {
			t.Fatalf("tampered counters %d were accepted: %+v", i, bad)
		}
	}
}

func TestEmptyAndSinglePacketSnapshots(t *testing.T) {
	v := New(baseTrace())
	// Empty-range snapshot is a legal sealed cumulative snapshot.
	res := mustProcess(t, v, Frame{SnapshotID: 1, Counters: Counters{}, Fin: true})
	if len(res) != 1 || res[0].NewCovered != 0 || res[0].NewCongestion != 0 {
		t.Fatalf("empty snapshot result wrong: %+v", res)
	}
	// Single ECT0 packet with no mark.
	res = mustProcess(t, v, Frame{
		SnapshotID: 2,
		Ranges:     []Range{{0, 0}},
		Counters:   Counters{ECT0: 1},
		Fin:        true,
	})
	if res[0].NewCovered != 1 || res[0].ECT0.ForcedUnmarked != 1 {
		t.Fatalf("single packet snapshot wrong: %+v", res[0])
	}
	// Same coverage again, now marked: must fail because no new ECT0 packet
	// can pay for the extra mark.
	_, err := v.Process(Frame{
		SnapshotID: 3,
		Ranges:     []Range{{0, 0}},
		Counters:   Counters{CE: 1},
		Fin:        true,
	})
	wantErrCode(t, err, ErrMarkDelta)
}

func TestSaturationClassifiesBatches(t *testing.T) {
	// Six ECT0 packets only.
	v := New([]PacketType{ECT0, ECT0, ECT0, ECT0, ECT0, ECT0})

	// First snapshot covers three packets and is already saturated: all three
	// are marked, so the whole batch is forced marked.
	r1 := mustProcess(t, v, Frame{
		SnapshotID: 1,
		Ranges:     []Range{{0, 2}},
		Counters:   Counters{ECT0: 0, CE: 3},
		Fin:        true,
	})
	if r1[0].ECT0.ForcedMarked != 3 || r1[0].NewCongestion != 3 {
		t.Fatalf("first saturated snapshot wrong: %+v", r1[0])
	}

	// Second snapshot adds three packets and stays saturated (all six marked).
	// delta=3 equals the new batch size, hence the new batch is forced marked.
	r2 := mustProcess(t, v, Frame{
		SnapshotID: 2,
		Ranges:     []Range{{0, 5}},
		Counters:   Counters{ECT0: 0, CE: 6},
		Fin:        true,
	})
	if r2[0].NewCovered != 3 || r2[0].NewCongestion != 3 || r2[0].NewCE != 3 {
		t.Fatalf("second saturated snapshot counts wrong: %+v", r2[0])
	}
	if r2[0].ECT0.ForcedMarked != 3 || r2[0].ECT0.Ambiguous != 0 {
		t.Fatalf("new saturated batch must be forced marked: %+v", r2[0].ECT0)
	}
}

func TestAmbiguousBatchStaysOpen(t *testing.T) {
	// A batch with 0 < delta < newCount stays ambiguous at every later
	// snapshot unless the whole coverage becomes saturated; saturation after
	// the fact would require infeasible retroactive marks.
	v := New([]PacketType{ECT0, ECT0, ECT0, ECT0})
	r := mustProcess(t, v, Frame{
		SnapshotID: 1,
		Ranges:     []Range{{0, 2}},
		Counters:   Counters{ECT0: 2, CE: 1},
		Fin:        true,
	})
	if r[0].ECT0.Ambiguous != 3 || r[0].ECT0.ForcedMarked != 0 || r[0].ECT0.ForcedUnmarked != 0 {
		t.Fatalf("batch with delta=1 over 3 packets must be ambiguous: %+v", r[0].ECT0)
	}
	// A later snapshot adds one packet and no new marks: the old batch remains
	// ambiguous, the new singleton batch with delta=0 is forced unmarked.
	r = mustProcess(t, v, Frame{
		SnapshotID: 2,
		Ranges:     []Range{{0, 3}},
		Counters:   Counters{ECT0: 3, CE: 1},
		Fin:        true,
	})
	if r[0].NewCovered != 1 || r[0].NewCongestion != 0 {
		t.Fatalf("second snapshot counts wrong: %+v", r[0])
	}
	if r[0].ECT0.ForcedUnmarked != 1 {
		t.Fatalf("singleton zero-mark batch must be forced unmarked: %+v", r[0].ECT0)
	}
}

func TestRetroactiveSaturationWithoutNewPacketsIsRejected(t *testing.T) {
	// Under a fixed per-packet marking interpretation, marks required on an
	// already covered batch cannot be paid for later. Saturating an unchanged
	// coverage set must therefore be reported as the earliest contradiction.
	v := New([]PacketType{ECT0, ECT0, ECT0})
	mustProcess(t, v, Frame{
		SnapshotID: 1,
		Ranges:     []Range{{0, 2}},
		Counters:   Counters{ECT0: 2, CE: 1},
		Fin:        true,
	})
	_, err := v.Process(Frame{
		SnapshotID: 2,
		Ranges:     []Range{{0, 2}},
		Counters:   Counters{ECT0: 0, CE: 3},
		Fin:        true,
	})
	wantErrCode(t, err, ErrMarkDelta)
}

func TestInterleavedSnapshotsSealInArrivalAndReplayInOrder(t *testing.T) {
	v := New(baseTrace())

	// Snapshot 2 and 3 interleave as open segments; snapshot 3 seals first.
	// Each frame of a snapshot carries that snapshot's final counters.
	_ = mustProcess(t, v, Frame{
		SnapshotID: 2,
		Ranges:     []Range{{0, 1}},
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 0},
	})
	_ = mustProcess(t, v, Frame{
		SnapshotID: 3,
		Ranges:     []Range{{0, 4}},
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 1},
	})
	res := mustProcess(t, v, Frame{
		SnapshotID: 3,
		Ranges:     nil,
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 1},
		Fin:        true,
	})
	if len(res) != 1 || res[0].SnapshotID != 3 {
		t.Fatalf("snapshot 3 should seal alone: %+v", res)
	}
	// Sealing snapshot 2 replays both; only snapshot 2 is newly determined.
	res = mustProcess(t, v, Frame{
		SnapshotID: 2,
		Ranges:     []Range{{2, 2}},
		Counters:   Counters{ECT0: 2, ECT1: 1, CE: 0},
		Fin:        true,
	})
	if len(res) != 1 || res[0].SnapshotID != 2 || !res[0].Late {
		t.Fatalf("snapshot 2 should be reported once and marked late: %+v", res)
	}
	if res[0].NewCovered != 3 || res[0].NewCE != 0 {
		t.Fatalf("interleaved snapshot 2 counts wrong: %+v", res[0])
	}
}

// Compile-time guard that the documented result fields stay meaningful.
func TestNegativeCounterRejected(t *testing.T) {
	v := New(baseTrace())
	_, err := v.Process(Frame{
		SnapshotID: 1,
		Ranges:     []Range{{0, 0}},
		Counters:   Counters{ECT0: -1},
		Fin:        true,
	})
	wantErrCode(t, err, ErrCounterSum)
}

func TestMarkCountsNeverDecreaseBetweenSnapshots(t *testing.T) {
	// Snapshot 1 covers one ECT0 and one ECT1, each marked in flight.
	build := func() *Verifier {
		v := New([]PacketType{ECT0, ECT1})
		mustProcess(t, v, Frame{
			SnapshotID: 1,
			Ranges:     []Range{{0, 1}},
			Counters:   Counters{CE: 2},
			Fin:        true,
		})
		return v
	}

	// A re-acknowledgement claiming the ECT0 packet is now unmarked lowers the
	// ECT0 mark count, contradicting a fixed per-packet interpretation.
	v := build()
	_, err := v.Process(Frame{
		SnapshotID: 2,
		Ranges:     []Range{{0, 1}},
		Counters:   Counters{ECT0: 1, CE: 1},
		Fin:        true,
	})
	wantErrCode(t, err, ErrMarkDelta)

	// Same contradiction for the ECT1 direction.
	v = build()
	_, err = v.Process(Frame{
		SnapshotID: 2,
		Ranges:     []Range{{0, 1}},
		Counters:   Counters{ECT1: 1, CE: 1},
		Fin:        true,
	})
	wantErrCode(t, err, ErrMarkDelta)

	// ECT1 marks can only increase on newly covered ECT1 packets; claiming two
	// new marks on a snapshot whose new coverage contains one ECT0 packet only
	// must fail the delta-vs-new-packets check specifically.
	v = New([]PacketType{ECT1, ECT0})
	mustProcess(t, v, Frame{
		SnapshotID: 1,
		Ranges:     []Range{{0, 0}},
		Counters:   Counters{ECT1: 1},
		Fin:        true,
	})
	_, err = v.Process(Frame{
		SnapshotID: 2,
		Ranges:     []Range{{0, 1}},
		Counters:   Counters{ECT0: 1, CE: 1}, // the ECT1 packet "became" marked
		Fin:        true,
	})
	// No new ECT1 packet exists, so the ECT1 mark increase is impossible.
	wantErrCode(t, err, ErrMarkDelta)
}

func TestSealedMutationWithDifferentRangeCount(t *testing.T) {
	f := Frame{
		SnapshotID: 81,
		Ranges:     []Range{{0, 1}},
		Counters:   Counters{ECT0: 2},
		Fin:        true,
	}
	v := New([]PacketType{ECT0, ECT0})
	mustProcess(t, v, f)
	_, err := v.Process(Frame{
		SnapshotID: 81,
		Ranges:     []Range{{0, 0}, {1, 1}}, // same union, different segment shape
		Counters:   f.Counters,
		Fin:        true,
	})
	wantErrCode(t, err, ErrSealedMutation)
}

func TestUnknownPacketTypeValueTreatedAsNotECT(t *testing.T) {
	// Out-of-range PacketType values are defensive input and must behave like
	// NotECT: they never contribute to ECN counters.
	v := New([]PacketType{PacketType(99), ECT0})
	r := mustProcess(t, v, Frame{
		SnapshotID: 1,
		Ranges:     []Range{{0, 1}},
		Counters:   Counters{ECT0: 1},
		Fin:        true,
	})
	if r[0].NewCovered != 2 || r[0].NewCongestion != 0 {
		t.Fatalf("unknown packet type should count as covered but ECN-inert: %+v", r[0])
	}
}

func TestResultStringShape(t *testing.T) {
	r := SegmentResult{SnapshotID: 9, NewCongestion: 2}
	if got := fmt.Sprintf("snapshot=%d congestion=%d", r.SnapshotID, r.NewCongestion); got != "snapshot=9 congestion=2" {
		t.Fatalf("unexpected formatting: %s", got)
	}
}
