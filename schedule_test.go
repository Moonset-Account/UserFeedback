package wfqreplay_test

import (
	"math/big"
	"testing"

	"wfqreplay"
)

func mustRat(t *testing.T, text string) *big.Rat {
	t.Helper()
	r, ok := new(big.Rat).SetString(text)
	if !ok {
		t.Fatalf("invalid exact rational %q", text)
	}
	return r
}

func assertRat(t *testing.T, got *big.Rat, want, label string) {
	t.Helper()
	if got == nil {
		t.Fatalf("%s: expected %s, got nil", label, want)
	}
	if got.Cmp(mustRat(t, want)) != 0 {
		t.Fatalf("%s: got %s, want %s", label, got.RatString(), want)
	}
}

func traceByID(t *testing.T, res *wfqreplay.Result, id string) wfqreplay.PacketTrace {
	t.Helper()
	for _, tr := range res.PacketTraces {
		if tr.ID == id {
			return tr
		}
	}
	t.Fatalf("packet %q not found", id)
	return wfqreplay.PacketTrace{}
}

func assertOrder(t *testing.T, res *wfqreplay.Result, wantIDs ...string) {
	t.Helper()
	if len(res.SendIDs) != len(wantIDs) {
		t.Fatalf("send IDs = %v, want %v", res.SendIDs, wantIDs)
	}
	for i, want := range wantIDs {
		if res.SendIDs[i] != want {
			t.Fatalf("send order position %d = %q, want %q; full order %v", i+1, res.SendIDs[i], want, res.SendIDs)
		}
	}
}

func TestEqualWeightsAndSameTagUseEnqueueOrder(t *testing.T) {
	res, err := wfqreplay.Schedule(wfqreplay.Input{
		Rate: 10,
		Flows: []wfqreplay.FlowSpec{
			{ID: "A", Weight: 1},
			{ID: "B", Weight: 1},
		},
		Packets: []wfqreplay.PacketSpec{
			{ID: "A1", Flow: "A", Arrival: 0, Length: 10},
			{ID: "B1", Flow: "B", Arrival: 0, Length: 10},
		},
	})
	if err != nil {
		t.Fatalf("Schedule returned error: %v", err)
	}

	a := traceByID(t, res, "A1")
	b := traceByID(t, res, "B1")
	assertRat(t, a.VirtualStart, "0", "A virtual start")
	assertRat(t, a.VirtualFinish, "10", "A virtual finish")
	assertRat(t, a.ActualStart, "0", "A actual start")
	assertRat(t, a.ActualFinish, "1", "A actual finish")
	if a.SendOrder != 1 || a.EnqueueOrder != 1 {
		t.Fatalf("A ordering fields = enqueue %d send %d", a.EnqueueOrder, a.SendOrder)
	}

	assertRat(t, b.VirtualStart, "0", "B virtual start")
	assertRat(t, b.VirtualFinish, "10", "B virtual finish")
	assertRat(t, b.ActualStart, "1", "B actual start")
	assertRat(t, b.ActualFinish, "2", "B actual finish")
	if b.SendOrder != 2 || b.EnqueueOrder != 2 {
		t.Fatalf("B ordering fields = enqueue %d send %d", b.EnqueueOrder, b.SendOrder)
	}
	assertOrder(t, res, "A1", "B1")
}

func TestWeightChangesVirtualTagAndSelection(t *testing.T) {
	res, err := wfqreplay.Schedule(wfqreplay.Input{
		Rate: 10,
		Flows: []wfqreplay.FlowSpec{
			{ID: "A", Weight: 1},
			{ID: "B", Weight: 2},
		},
		Packets: []wfqreplay.PacketSpec{
			{ID: "A-long-virtual", Flow: "A", Arrival: 0, Length: 10},
			{ID: "B-high-weight", Flow: "B", Arrival: 0, Length: 10},
		},
	})
	if err != nil {
		t.Fatalf("Schedule returned error: %v", err)
	}

	a := traceByID(t, res, "A-long-virtual")
	b := traceByID(t, res, "B-high-weight")
	assertRat(t, a.VirtualFinish, "10", "A tag")
	assertRat(t, b.VirtualFinish, "5", "B tag")
	assertRat(t, b.ActualStart, "0", "B actual start")
	assertRat(t, b.ActualFinish, "1", "B actual finish")
	assertRat(t, a.ActualStart, "1", "A actual start")
	assertRat(t, a.ActualFinish, "2", "A actual finish")
	assertOrder(t, res, "B-high-weight", "A-long-virtual")
}

func TestSameFlowTagsAreSequentialAndActualPacketsAreAtomic(t *testing.T) {
	res, err := wfqreplay.Schedule(wfqreplay.Input{
		Rate:  4,
		Flows: []wfqreplay.FlowSpec{{ID: "A", Weight: 2}},
		Packets: []wfqreplay.PacketSpec{
			{ID: "A1", Flow: "A", Arrival: 0, Length: 3},
			{ID: "A2", Flow: "A", Arrival: 0, Length: 5},
			{ID: "A3", Flow: "A", Arrival: 2, Length: 7},
		},
	})
	if err != nil {
		t.Fatalf("Schedule returned error: %v", err)
	}

	a1 := traceByID(t, res, "A1")
	a2 := traceByID(t, res, "A2")
	a3 := traceByID(t, res, "A3")

	// At t=0 V=0. Tags are L/w.
	assertRat(t, a1.VirtualStart, "0", "A1 VS")
	assertRat(t, a1.VirtualFinish, "3/2", "A1 VF")
	assertRat(t, a2.VirtualStart, "3/2", "A2 VS")
	assertRat(t, a2.VirtualFinish, "4", "A2 VF")

	// A1 transmits [0,3/4], A2 [3/4,2]. A3 arrives at integer 2 while A2
	// is transmitting; it cannot preempt and starts at 2.
	assertRat(t, a1.ActualStart, "0", "A1 AS")
	assertRat(t, a1.ActualFinish, "3/4", "A1 AF")
	assertRat(t, a2.ActualStart, "3/4", "A2 AS")
	assertRat(t, a2.ActualFinish, "2", "A2 AF")
	assertRat(t, a3.ActualStart, "2", "A3 AS")
	assertRat(t, a3.ActualFinish, "15/4", "A3 AF = 2 + 7/4")

	// Ideal one-flow clock reaches V=4 at real t=2, exactly when A2's tag
	// interval finishes and A3 arrives. Thus max(V(2), previous F=4) = 4.
	assertRat(t, a3.VirtualStart, "4", "A3 VS")
	assertRat(t, a3.VirtualFinish, "15/2", "A3 VF = 4 + 7/2")
	assertOrder(t, res, "A1", "A2", "A3")
}

func TestIdleGapFreezesVirtualClockAndJumpsActualClock(t *testing.T) {
	res, err := wfqreplay.Schedule(wfqreplay.Input{
		Rate: 10,
		Packets: []wfqreplay.PacketSpec{
			{ID: "old", Flow: "A", Arrival: 0, Length: 10, Weight: 1},
			{ID: "new", Flow: "B", Arrival: 100, Length: 10, Weight: 1},
		},
	})
	if err != nil {
		t.Fatalf("Schedule returned error: %v", err)
	}

	old := traceByID(t, res, "old")
	next := traceByID(t, res, "new")
	assertRat(t, old.VirtualFinish, "10", "old tag")
	assertRat(t, old.ActualStart, "0", "old actual start")
	assertRat(t, old.ActualFinish, "1", "old actual finish")

	// GPS drains A at real t=1 and V=10. The server is idle until t=100, so
	// V remains 10; the new flow starts its tag at that retained clock.
	assertRat(t, next.VirtualStart, "10", "new virtual start after idle")
	assertRat(t, next.VirtualFinish, "20", "new virtual finish after idle")
	assertRat(t, next.ActualStart, "100", "new actual start")
	assertRat(t, next.ActualFinish, "101", "new actual finish")
	assertOrder(t, res, "old", "new")

	if len(res.IdealEmptyEvents) != 2 {
		t.Fatalf("ideal empty events = %d, want 2: %+v", len(res.IdealEmptyEvents), res.IdealEmptyEvents)
	}
	assertRat(t, res.IdealEmptyEvents[0].RealTime, "1", "old ideal empty time")
	assertRat(t, res.IdealEmptyEvents[0].VirtualClock, "10", "old ideal empty V")
	assertRat(t, res.IdealEmptyEvents[1].RealTime, "101", "new ideal empty time")
	assertRat(t, res.IdealEmptyEvents[1].VirtualClock, "20", "new ideal empty V")
}
