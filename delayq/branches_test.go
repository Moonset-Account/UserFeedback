package delayq

import (
	"strings"
	"testing"
	"time"
)

func TestResolveString_AllKinds(t *testing.T) {
	z := testZone()
	gap := z.Instant(NewLocalClock(NewDate(2026, time.March, 9), 2, 30, 0, 0))
	if !strings.Contains(gap.String(), "gap(") {
		t.Fatalf("gap string = %q", gap.String())
	}
	rep := z.Instant(NewLocalClock(NewDate(2026, time.November, 2), 1, 30, 0, 0).WithFold(1))
	if !strings.Contains(rep.String(), "repeated(") {
		t.Fatalf("repeated string = %q", rep.String())
	}
	normal := z.Instant(NewLocalClock(NewDate(2026, time.June, 15), 12, 0, 0, 0))
	if !strings.Contains(normal.String(), "normal(") {
		t.Fatalf("normal string = %q", normal.String())
	}
}

func TestEnqueue_BornExpiredAndStatsExpired(t *testing.T) {
	// Saturday with a 1h bound cannot reach Monday's window.
	start := time.Date(2026, time.June, 13, 0, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(9, 0, 0, 18, 0, 0))
	original := NewLocalClock(NewDate(2026, time.June, 13), 12, 0, 0, 0)
	m, err := q.Enqueue(testTenant, "born-expired", nil, original, time.Hour)
	if err != nil {
		t.Fatalf("Enqueue: %v", err)
	}
	if m.State != StateExpired {
		t.Fatalf("born state = %q, want expired", m.State)
	}
	stats := q.Stats()
	if stats.Expired != 1 {
		t.Fatalf("stats = %+v, want 1 expired", stats)
	}
	// Expired messages are never dispatched.
	if _, _, derr := q.Dispatch("w", time.Minute); derr == nil {
		t.Fatal("expired message must not be dispatched")
	}
	if v := q.CalendarVersion(testTenant); v != 1 {
		t.Fatalf("calendar version = %d, want 1", v)
	}
}

// TestReplay_ExpiredEventWhileLeased covers the scheduled/expired-while-leased
// audit branch using a hand-crafted invalid stream.
func TestReplay_ExpiredEventWhileLeased(t *testing.T) {
	events := []Event{
		{Seq: 1, Type: EvEnqueued, Tenant: "t", Key: "k"},
		{Seq: 2, Type: EvDispatched, Tenant: "t", Key: "k", Attempt: 1, AttemptID: "t:k#1", Fence: 1},
		{Seq: 3, Type: EvExpired, Tenant: "t", Key: "k", Attempt: 1, AttemptID: "t:k#1"},
	}
	res, err := Replay(events)
	if err == nil {
		t.Fatal("expected invalid-transition anomaly for expiry while leased")
	}
	var found bool
	for _, a := range res.Anomalies {
		if a.Kind == AnomalyInvalidTransition {
			found = true
		}
	}
	if !found {
		t.Fatalf("anomalies = %+v", res.Anomalies)
	}
}
