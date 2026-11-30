package delayq

import (
	"testing"
	"time"
)

// buildLifecycleEvents drives a full lifecycle and returns its event log.
func buildLifecycleEvents(t *testing.T) []Event {
	t.Helper()
	start := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	q, vc := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(0, 0, 0, 23, 59, 59))
	if _, err := q.Enqueue(testTenant, "m1", nil,
		NewLocalClock(NewDate(2026, time.June, 15), 9, 0, 0, 0), 72*time.Hour); err != nil {
		t.Fatal(err)
	}
	lease, _, err := q.Dispatch("w1", 30*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	vc.Advance(31 * time.Second)
	if rep := q.ReclaimExpired(0); rep.Reclaimed != 1 {
		t.Fatalf("reclaim = %+v", rep)
	}
	lease2, _, err := q.Dispatch("w2", time.Minute)
	if err != nil {
		t.Fatal(err)
	}
	ref := AttemptRef{Tenant: testTenant, Key: "m1", Attempt: lease2.Attempt,
		Fence: lease2.Fence, Worker: "w2"}
	if err := q.Ack(ref); err != nil {
		t.Fatal(err)
	}
	_ = lease
	return q.Events()
}

func TestReplay_HappyPathRoundTrip(t *testing.T) {
	events := buildLifecycleEvents(t)
	res, err := Replay(events)
	if err != nil {
		t.Fatalf("clean stream reported anomalies: %v", err)
	}
	if len(res.Messages) != 1 {
		t.Fatalf("recovered messages = %d, want 1", len(res.Messages))
	}
	m := res.Messages[0]
	if m.State != StateAcked || m.Attempt != 2 {
		t.Fatalf("recovered = %+v, want acked attempt 2", m)
	}
	if res.Calendars[testTenant] != 1 {
		t.Fatalf("calendar version = %d, want 1", res.Calendars[testTenant])
	}
	// Attempt #1 was dispatched once (then reclaimed); #2 once (then acked).
	if m.DispatchCount["tenant-a:m1#1"] != 1 || m.DispatchCount["tenant-a:m1#2"] != 1 {
		t.Fatalf("dispatch counts = %+v", m.DispatchCount)
	}
}

func TestReplay_TruncatedStreamLeavesLeasedState(t *testing.T) {
	events := buildLifecycleEvents(t)
	// Cut the stream right after the first dispatch event.
	var cut []Event
	for _, e := range events {
		cut = append(cut, e)
		if e.Type == EvDispatched {
			break
		}
	}
	res, err := Replay(cut)
	if err != nil {
		t.Fatalf("truncated stream should not be structurally anomalous: %v", err)
	}
	m := res.Messages[0]
	if m.State != StateLeased {
		t.Fatalf("truncated recovery state = %s, want leased", m.State)
	}
}

func TestReplay_OrphanEventDetected(t *testing.T) {
	events := buildLifecycleEvents(t)
	// Drop the enqueue event; every later message event becomes an orphan.
	var tampered []Event
	for _, e := range events {
		if e.Type == EvEnqueued {
			continue
		}
		tampered = append(tampered, e)
	}
	res, err := Replay(tampered)
	if err == nil {
		t.Fatal("expected anomalies for orphan events")
	}
	var orphans int
	for _, a := range res.Anomalies {
		if a.Kind == AnomalyOrphanEvent {
			orphans++
		}
	}
	if orphans == 0 {
		t.Fatalf("no orphan anomaly in %+v", res.Anomalies)
	}
}

func TestReplay_DuplicateDispatchDetected(t *testing.T) {
	events := buildLifecycleEvents(t)
	// Duplicate the first dispatch event, keeping unique seq numbers.
	var tampered []Event
	var dup *Event
	for i := range events {
		tampered = append(tampered, events[i])
		if events[i].Type == EvDispatched && dup == nil {
			d := events[i]
			dup = &d
		}
	}
	if dup == nil {
		t.Fatal("test setup: no dispatch event found")
	}
	// Shift every following sequence number to keep them unique.
	for i := range tampered {
		if tampered[i].Seq > dup.Seq {
			tampered[i].Seq++
		}
	}
	d := *dup
	d.Seq = dup.Seq + 1
	// Seq numbers are 1-based; insert d immediately after the original event.
	insertAt := int(dup.Seq)
	tampered = append(tampered[:insertAt], append([]Event{d}, tampered[insertAt:]...)...)

	res, err := Replay(tampered)
	if err == nil {
		t.Fatal("expected duplicate-dispatch anomaly")
	}
	var found bool
	for _, a := range res.Anomalies {
		if a.Kind == AnomalyDuplicateDispatch {
			found = true
		}
	}
	if !found {
		t.Fatalf("no duplicate-dispatch anomaly in %+v", res.Anomalies)
	}
}

func TestReplay_DuplicateAndOutOfOrderSequenceDetected(t *testing.T) {
	events := buildLifecycleEvents(t)
	tampered := append([]Event(nil), events...)
	tampered[len(tampered)-1].Seq = tampered[0].Seq // collide with the first seq
	res, err := Replay(tampered)
	if err == nil {
		t.Fatal("expected sequence anomaly")
	}
	var dupSeq bool
	for _, a := range res.Anomalies {
		if a.Kind == AnomalyDuplicateSeq {
			dupSeq = true
		}
	}
	if !dupSeq {
		t.Fatalf("no duplicate-seq anomaly in %+v", res.Anomalies)
	}

	// Out-of-order: swap two adjacent events while keeping seqs unique.
	if len(events) < 3 {
		t.Fatal("need at least 3 events")
	}
	ooo := append([]Event(nil), events...)
	ooo[1], ooo[2] = ooo[2], ooo[1]
	res2, err := Replay(ooo)
	if err == nil {
		t.Fatal("expected out-of-order anomaly")
	}
	var oooFound bool
	for _, a := range res2.Anomalies {
		if a.Kind == AnomalyOutOfOrderSeq {
			oooFound = true
		}
	}
	if !oooFound {
		t.Fatalf("no out-of-order anomaly in %+v", res2.Anomalies)
	}
}

func TestReplay_MissingDerivationDetectedAsUnknownAttempt(t *testing.T) {
	events := buildLifecycleEvents(t)
	// Remove the reclaim event that derives attempt #2; the following
	// dispatch of #2 is then an omission in the chain.
	var tampered []Event
	for _, e := range events {
		if e.Type == EvReclaimed {
			continue
		}
		tampered = append(tampered, e)
	}
	res, err := Replay(tampered)
	if err == nil {
		t.Fatal("expected unknown-attempt anomaly")
	}
	var found bool
	for _, a := range res.Anomalies {
		if a.Kind == AnomalyUnknownAttempt || a.Kind == AnomalyFenceMismatch {
			found = true
		}
	}
	if !found {
		t.Fatalf("no omission anomaly in %+v", res.Anomalies)
	}
}

func TestReplay_FenceMismatchDetected(t *testing.T) {
	events := buildLifecycleEvents(t)
	var tampered []Event
	for _, e := range events {
		if e.Type == EvAcked {
			e.Fence += 4242
		}
		tampered = append(tampered, e)
	}
	res, err := Replay(tampered)
	if err == nil {
		t.Fatal("expected fence anomaly")
	}
	var found bool
	for _, a := range res.Anomalies {
		if a.Kind == AnomalyFenceMismatch {
			found = true
		}
	}
	if !found {
		t.Fatalf("no fence anomaly in %+v", res.Anomalies)
	}
}

func TestReplay_DuplicateEnqueueDetected(t *testing.T) {
	events := buildLifecycleEvents(t)
	var dup Event
	for _, e := range events {
		if e.Type == EvEnqueued {
			dup = e
			break
		}
	}
	dup.Seq = int64(len(events)) + 1
	tampered := append(append([]Event(nil), events...), dup)
	res, err := Replay(tampered)
	if err == nil {
		t.Fatal("expected duplicate-enqueue anomaly")
	}
	var found bool
	for _, a := range res.Anomalies {
		if a.Kind == AnomalyDuplicateEnqueue {
			found = true
		}
	}
	if !found {
		t.Fatalf("no duplicate-enqueue anomaly in %+v", res.Anomalies)
	}
}
