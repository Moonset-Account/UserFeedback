package wfqreplay_test

import (
	"math/big"
	"testing"

	"wfqreplay"
)

func findEmptyEvent(t *testing.T, res *wfqreplay.Result, flow string) wfqreplay.IdealEmptyEvent {
	t.Helper()
	for _, ev := range res.IdealEmptyEvents {
		if ev.Flow == flow {
			return ev
		}
	}
	t.Fatalf("ideal empty event for flow %q not found; events=%+v", flow, res.IdealEmptyEvents)
	return wfqreplay.IdealEmptyEvent{}
}

func findSpecialInterval(t *testing.T, res *wfqreplay.Result, flow string) wfqreplay.SpecialInterval {
	t.Helper()
	for _, sp := range res.SpecialIntervals {
		if sp.Flow == flow {
			return sp
		}
	}
	t.Fatalf("special interval for flow %q not found; intervals=%+v", flow, res.SpecialIntervals)
	return wfqreplay.SpecialInterval{}
}

func tagLess(a, b wfqreplay.PacketTrace) bool {
	if cmp := a.VirtualFinish.Cmp(b.VirtualFinish); cmp != 0 {
		return cmp < 0
	}
	return a.EnqueueOrder < b.EnqueueOrder
}

// TestIdealEmptyWhileLastPacketRemainsAtEgress is the central reconciliation
// case. A high-weight tiny A packet completes in the ideal GPS server at
// t=1101/1000, while the long X packet occupies the real non-preemptive
// egress until t=10 and A itself is not transmitted until t=10.1.
//
// B arrives at t=5. Correct GPS accounting removes A's weight after 1.101,
// so V(5)=49 rather than the value obtained by incorrectly keeping A active.
func TestIdealEmptyWhileLastPacketRemainsAtEgress(t *testing.T) {
	res, err := wfqreplay.Schedule(wfqreplay.Input{
		Rate: 10,
		Flows: []wfqreplay.FlowSpec{
			{ID: "X", Weight: 1},
			{ID: "A", Weight: 100},
			{ID: "B", Weight: 1},
		},
		Packets: []wfqreplay.PacketSpec{
			{ID: "X-long", Flow: "X", Arrival: 0, Length: 100},
			{ID: "A-tiny", Flow: "A", Arrival: 1, Length: 1},
			{ID: "B-mid", Flow: "B", Arrival: 5, Length: 10},
		},
	})
	if err != nil {
		t.Fatalf("Schedule returned error: %v", err)
	}

	x := traceByID(t, res, "X-long")
	a := traceByID(t, res, "A-tiny")
	b := traceByID(t, res, "B-mid")

	assertRat(t, x.VirtualStart, "0", "X VS")
	assertRat(t, x.VirtualFinish, "100", "X VF")
	assertRat(t, x.ActualStart, "0", "X AS")
	assertRat(t, x.ActualFinish, "10", "X AF")

	assertRat(t, a.VirtualStart, "10", "A VS (V(1) after X alone)")
	assertRat(t, a.VirtualFinish, "1001/100", "A VF = 10 + 1/100")
	assertRat(t, a.ActualStart, "10", "A AS after non-preemptive X")
	assertRat(t, a.ActualFinish, "101/10", "A AF = 10 + 1/10")

	assertRat(t, b.VirtualStart, "49", "B VS after A is removed from GPS")
	assertRat(t, b.VirtualFinish, "59", "B VF = 49 + 10/1")
	assertRat(t, b.ActualStart, "101/10", "B AS after A")
	assertRat(t, b.ActualFinish, "111/10", "B AF = 10.1 + 1")

	assertOrder(t, res, "X-long", "A-tiny", "B-mid")

	evA := findEmptyEvent(t, res, "A")
	assertRat(t, evA.RealTime, "1101/1000", "A ideal empty real time")
	assertRat(t, evA.VirtualClock, "1001/100", "A ideal empty virtual clock")

	evB := findEmptyEvent(t, res, "B")
	assertRat(t, evB.RealTime, "7", "B ideal empty real time")
	assertRat(t, evB.VirtualClock, "59", "B ideal empty virtual clock")

	evX := findEmptyEvent(t, res, "X")
	assertRat(t, evX.RealTime, "111/10", "X ideal empty real time")
	assertRat(t, evX.VirtualClock, "100", "X ideal empty virtual clock")

	if len(res.SpecialIntervals) != 2 {
		t.Fatalf("special intervals = %d (%+v), want A and B", len(res.SpecialIntervals), res.SpecialIntervals)
	}
	spA := findSpecialInterval(t, res, "A")
	assertRat(t, spA.IdealEmptyAt, "1101/1000", "A special start")
	assertRat(t, spA.ActualStart, "10", "A special actual start")
	assertRat(t, spA.ActualFinish, "101/10", "A special end")

	spB := findSpecialInterval(t, res, "B")
	assertRat(t, spB.IdealEmptyAt, "7", "B special start")
	assertRat(t, spB.ActualStart, "101/10", "B special actual start")
	assertRat(t, spB.ActualFinish, "111/10", "B special end")
}

func TestStaggeredArrivalsAndFractionalTransmission(t *testing.T) {
	res, err := wfqreplay.Schedule(wfqreplay.Input{
		Rate: 3,
		Flows: []wfqreplay.FlowSpec{
			{ID: "A", Weight: 1},
			{ID: "B", Weight: 3},
		},
		Packets: []wfqreplay.PacketSpec{
			{ID: "A1", Flow: "A", Arrival: 0, Length: 2},
			{ID: "B1", Flow: "B", Arrival: 1, Length: 3},
			{ID: "A2", Flow: "A", Arrival: 2, Length: 1},
		},
	})
	if err != nil {
		t.Fatalf("Schedule returned error: %v", err)
	}

	a1 := traceByID(t, res, "A1")
	b1 := traceByID(t, res, "B1")
	a2 := traceByID(t, res, "A2")

	// A1: F=2. It starts at 0 and its atomic transmission takes 2/3.
	assertRat(t, a1.VirtualFinish, "2", "A1 tag")
	assertRat(t, a1.ActualStart, "0", "A1 start")
	assertRat(t, a1.ActualFinish, "2/3", "A1 end")

	// A1's ideal fluid drain occurs at t=2/3. By t=1 the one-flow virtual
	// clock has reached V=2. B arrives at t=1, so B starts at V(1)=3? Wait:
	// after A drains at 2/3, V=F_A1=2; from 2/3 to 1 with no backlog? B has
	// not arrived, so GPS is idle and V stays 2. At t=1 B arrives. Need
	// recompute: V(1)=2, not 3. The test expectations below encode the
	// implemented frozen-idle convention and are checked explicitly.
	assertRat(t, b1.VirtualStart, "2", "B1 VS after idle between A drain and B arrival")
	assertRat(t, b1.VirtualFinish, "3", "B1 VF = 2 + 3/3")
	// B arrived at integer t=1, but the real egress is transmitting A1 until
	// 2/3? Wait A1 actual duration 2/3 ends before t=1, so at t=2/3 egress
	// becomes idle and waits until B arrives at t=1. Thus B actual [1,2].
	assertRat(t, b1.ActualStart, "1", "B1 start after egress idle")
	assertRat(t, b1.ActualFinish, "2", "B1 end")

	// At t=2 A2 arrives exactly when B1's atomic transmission ends. Under
	// GPS, B alone from t=1 to t=2 has W=3 and dV/dt=3/3=1, so V(2)=3
	// (B's tag). A's previous finish marker is A1 F=2; hence A2 starts at 3.
	assertRat(t, a2.VirtualStart, "3", "A2 VS")
	assertRat(t, a2.VirtualFinish, "4", "A2 VF = 3 + 1")
	assertRat(t, a2.ActualStart, "2", "A2 start immediately after B")
	assertRat(t, a2.ActualFinish, "7/3", "A2 end = 2 + 1/3")
	assertOrder(t, res, "A1", "B1", "A2")
}

func TestInvalidInputsAreRejected(t *testing.T) {
	validPacket := wfqreplay.PacketSpec{ID: "p", Flow: "A", Arrival: 0, Length: 1, Weight: 1}
	cases := []struct {
		name  string
		input wfqreplay.Input
	}{
		{"zero rate", wfqreplay.Input{Rate: 0, Packets: []wfqreplay.PacketSpec{validPacket}}},
		{"negative rate", wfqreplay.Input{Rate: -2, Packets: []wfqreplay.PacketSpec{validPacket}}},
		{"no packets", wfqreplay.Input{Rate: 1, Packets: nil}},
		{"empty flow", wfqreplay.Input{Rate: 1, Packets: []wfqreplay.PacketSpec{{Arrival: 0, Length: 1, Weight: 1}}}},
		{"negative arrival", wfqreplay.Input{Rate: 1, Packets: []wfqreplay.PacketSpec{{Flow: "A", Arrival: -1, Length: 1, Weight: 1}}}},
		{"zero length", wfqreplay.Input{Rate: 1, Packets: []wfqreplay.PacketSpec{{Flow: "A", Arrival: 0, Length: 0, Weight: 1}}}},
		{"missing weight", wfqreplay.Input{Rate: 1, Packets: []wfqreplay.PacketSpec{{Flow: "A", Arrival: 0, Length: 1}}}},
		{"zero flow weight", wfqreplay.Input{
			Rate:    1,
			Flows:   []wfqreplay.FlowSpec{{ID: "A", Weight: 0}},
			Packets: []wfqreplay.PacketSpec{{Flow: "A", Arrival: 0, Length: 1}},
		}},
		{"conflicting flow weights", wfqreplay.Input{
			Rate:    1,
			Flows:   []wfqreplay.FlowSpec{{ID: "A", Weight: 1}, {ID: "A", Weight: 2}},
			Packets: []wfqreplay.PacketSpec{{Flow: "A", Arrival: 0, Length: 1}},
		}},
		{"packet overrides conflicting flow weight", wfqreplay.Input{
			Rate:    1,
			Flows:   []wfqreplay.FlowSpec{{ID: "A", Weight: 1}},
			Packets: []wfqreplay.PacketSpec{{Flow: "A", Arrival: 0, Length: 1, Weight: 2}},
		}},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := wfqreplay.Schedule(tc.input); err == nil {
				t.Fatalf("expected error for %s", tc.name)
			}
		})
	}
}

func TestScheduleSatisfiesExactReplayInvariantsAndOracleOrder(t *testing.T) {
	in := wfqreplay.Input{
		Rate: 7,
		Flows: []wfqreplay.FlowSpec{
			{ID: "A", Weight: 2},
			{ID: "B", Weight: 5},
			{ID: "C", Weight: 3},
		},
		Packets: []wfqreplay.PacketSpec{
			{ID: "A1", Flow: "A", Arrival: 0, Length: 11},
			{ID: "B1", Flow: "B", Arrival: 0, Length: 7},
			{ID: "C1", Flow: "C", Arrival: 1, Length: 13},
			{ID: "A2", Flow: "A", Arrival: 3, Length: 5},
			{ID: "B2", Flow: "B", Arrival: 4, Length: 3},
			{ID: "C2", Flow: "C", Arrival: 8, Length: 2},
		},
	}
	res, err := wfqreplay.Schedule(in)
	if err != nil {
		t.Fatalf("Schedule returned error: %v", err)
	}

	byID := make(map[string]wfqreplay.PacketTrace, len(res.PacketTraces))
	for _, tr := range res.PacketTraces {
		byID[tr.ID] = tr
	}
	if len(res.SendOrder) != len(in.Packets) {
		t.Fatalf("SendOrder length = %d, want %d", len(res.SendOrder), len(in.Packets))
	}

	var previousEnd *big.Rat
	for i, id := range res.SendIDs {
		tr := byID[id]
		if tr.SendOrder != i+1 {
			t.Errorf("%s SendOrder = %d, want %d", id, tr.SendOrder, i+1)
		}
		if res.SendOrder[i] != tr.Index {
			t.Errorf("SendOrder[%d] index = %d, trace index = %d", i, res.SendOrder[i], tr.Index)
		}

		wantTagStep := new(big.Rat).SetFrac64(tr.Length, tr.Weight)
		gotTagStep := new(big.Rat).Sub(tr.VirtualFinish, tr.VirtualStart)
		if gotTagStep.Cmp(wantTagStep) != 0 {
			t.Errorf("%s tag step = %s, want %s", id, gotTagStep.RatString(), wantTagStep.RatString())
		}
		wantDuration := new(big.Rat).SetFrac64(tr.Length, in.Rate)
		gotDuration := new(big.Rat).Sub(tr.ActualFinish, tr.ActualStart)
		if gotDuration.Cmp(wantDuration) != 0 {
			t.Errorf("%s actual duration = %s, want %s", id, gotDuration.RatString(), wantDuration.RatString())
		}
		if tr.ActualStart.Cmp(big.NewRat(tr.Arrival, 1)) < 0 {
			t.Errorf("%s starts at %s before arrival %d", id, tr.ActualStart.RatString(), tr.Arrival)
		}
		if previousEnd != nil && tr.ActualStart.Cmp(previousEnd) < 0 {
			t.Errorf("%s starts at %s before previous actual end %s", id, tr.ActualStart.RatString(), previousEnd.RatString())
		}
		previousEnd = tr.ActualFinish
	}

	// Independent selection oracle driven only by arrivals, exact tags and
	// enqueue sequence. It reproduces the non-preemptive boundary decisions.
	sent := make(map[string]bool)
	now := new(big.Rat)
	for sentCount := 0; sentCount < len(in.Packets); {
		var chosen *wfqreplay.PacketTrace
		for i := range res.PacketTraces {
			tr := &res.PacketTraces[i]
			if sent[tr.ID] || now.Cmp(big.NewRat(tr.Arrival, 1)) < 0 {
				continue
			}
			if chosen == nil || tagLess(*tr, *chosen) {
				chosen = tr
			}
		}
		if chosen == nil {
			nextArrival := int64(0)
			first := true
			for _, tr := range res.PacketTraces {
				if sent[tr.ID] {
					continue
				}
				if first || tr.Arrival < nextArrival {
					nextArrival = tr.Arrival
					first = false
				}
			}
			now.SetInt64(nextArrival)
			continue
		}

		if res.SendIDs[sentCount] != chosen.ID {
			t.Fatalf("step %d scheduler order %s, oracle chose %s (tags %s vs %s)",
				sentCount+1, res.SendIDs[sentCount], chosen.ID,
				byID[res.SendIDs[sentCount]].VirtualFinish.RatString(), chosen.VirtualFinish.RatString())
		}
		sent[chosen.ID] = true
		sentCount++
		now.Set(chosen.ActualFinish)
	}
}

func TestInputOrderIsPreservedInTraceSliceAndIDsAreGenerated(t *testing.T) {
	res, err := wfqreplay.Schedule(wfqreplay.Input{
		Rate: 1,
		Packets: []wfqreplay.PacketSpec{
			{Flow: "B", Arrival: 1, Length: 1, Weight: 1},
			{Flow: "A", Arrival: 0, Length: 1, Weight: 1},
		},
	})
	if err != nil {
		t.Fatalf("Schedule returned error: %v", err)
	}
	if res.PacketTraces[0].ID != "p0" || res.PacketTraces[1].ID != "p1" {
		t.Fatalf("generated IDs = %q, %q", res.PacketTraces[0].ID, res.PacketTraces[1].ID)
	}
	if res.PacketTraces[0].EnqueueOrder != 2 || res.PacketTraces[1].EnqueueOrder != 1 {
		t.Fatalf("enqueue orders = %d, %d; want input index 0 (arrival 1) seq 2 and index 1 (arrival 0) seq 1",
			res.PacketTraces[0].EnqueueOrder, res.PacketTraces[1].EnqueueOrder)
	}
	assertOrder(t, res, "p1", "p0")
}
