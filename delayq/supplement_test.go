package delayq

import (
	"errors"
	"testing"
	"time"
)

// TestPreempt_DerivesNewAttempt covers the externally initiated lease
// cancellation path and its distinct event type.
func TestPreempt_DerivesNewAttempt(t *testing.T) {
	start := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(0, 0, 0, 23, 59, 59))
	if _, err := q.Enqueue(testTenant, "p", nil,
		NewLocalClock(NewDate(2026, time.June, 15), 9, 0, 0, 0), 72*time.Hour); err != nil {
		t.Fatal(err)
	}
	lease, _, err := q.Dispatch("w1", time.Minute)
	if err != nil {
		t.Fatal(err)
	}
	ref := AttemptRef{Tenant: testTenant, Key: "p", Attempt: lease.Attempt,
		Fence: lease.Fence, Worker: "w1"}
	if err := q.Preempt(ref); err != nil {
		t.Fatalf("Preempt: %v", err)
	}
	m := q.Message(testTenant, "p")
	if m.State != StateQueued || m.Attempt != 2 ||
		m.CurrentAttempt != AttemptID("tenant-a:p#2") {
		t.Fatalf("after preempt: %+v", m)
	}
	if n := countEvents(q.Events(), EvPreempted); n != 1 {
		t.Fatalf("preempt events = %d, want 1", n)
	}
	// The preempted lease is no longer settleable.
	if err := q.Ack(ref); !errors.Is(err, ErrAttemptMismatch) {
		t.Fatalf("settle after preempt: err=%v, want ErrAttemptMismatch", err)
	}
}

// TestReclaimExpired_LimitAndExpiry covers the sweep cap and the branch where
// a reclaimed message cannot be rescheduled within its lateness bound.
func TestReclaimExpired_LimitAndExpiry(t *testing.T) {
	start := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	q, vc := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(0, 0, 0, 23, 59, 59))
	for _, key := range []IdemKey{"a", "b", "c"} {
		if _, err := q.Enqueue(testTenant, key, nil,
			NewLocalClock(NewDate(2026, time.June, 15), 9, 0, 0, 0), 72*time.Hour); err != nil {
			t.Fatal(err)
		}
	}
	if _, _, err := q.DispatchN("w1", 30*time.Second, 3); err != nil {
		t.Fatal(err)
	}
	vc.Advance(31 * time.Second)

	// Limit 1: only one lease is reclaimed per sweep.
	rep := q.ReclaimExpired(1)
	if rep.Reclaimed != 1 || rep.Scanned != 1 {
		t.Fatalf("limited sweep = %+v, want reclaimed=1 scanned=1", rep)
	}
	rep2 := q.ReclaimExpired(0)
	if rep2.Reclaimed != 2 {
		t.Fatalf("full sweep = %+v, want reclaimed=2", rep2)
	}
}

func TestReclaimExpired_ReclaimedMessageCanExpire(t *testing.T) {
	// Monday 06:00 UTC (11:00 local). The "loose" message at 10:00 local is
	// due immediately; after its lease lapses, a republished calendar that
	// removes Mon-Wed makes its next eligible window exceed the bound.
	start := time.Date(2026, time.June, 15, 6, 0, 0, 0, time.UTC)
	q, vc := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(9, 0, 0, 18, 0, 0))
	original := NewLocalClock(NewDate(2026, time.June, 15), 10, 0, 0, 0)
	if _, err := q.Enqueue(testTenant, "loose", nil, original, 48*time.Hour); err != nil {
		t.Fatal(err)
	}
	lease, _, err := q.Dispatch("w1", time.Minute)
	if err != nil {
		t.Fatalf("dispatch loose: %v", err)
	}
	// Publish a calendar that removes every nearby business date (Mon-Wed).
	holidays := []Date{
		NewDate(2026, time.June, 15), NewDate(2026, time.June, 16), NewDate(2026, time.June, 17),
	}
	if _, err := q.PublishCalendar(newTestCalendar(t, 2, NewWindow(9, 0, 0, 18, 0, 0), holidays...)); err != nil {
		t.Fatal(err)
	}
	vc.Advance(time.Minute)
	rep := q.ReclaimExpired(0)
	if rep.Expired != 1 || rep.Reclaimed != 1 {
		t.Fatalf("reclaim = %+v, want 1 reclaimed and expired", rep)
	}
	if got := q.Message(testTenant, "loose"); got.State != StateExpired {
		t.Fatalf("loose state = %q, want expired", got.State)
	}
	_ = lease
}

func TestSnapshot_OrderingAndDefensiveCopy(t *testing.T) {
	start := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(0, 0, 0, 23, 59, 59))
	calZ, err := NewCalendar("z-tenant", 1, testZone(), NewWindow(0, 0, 0, 23, 59, 59))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := q.PublishCalendar(calZ); err != nil {
		t.Fatal(err)
	}
	original := NewLocalClock(NewDate(2026, time.June, 15), 9, 0, 0, 0)
	if _, err := q.Enqueue("z-tenant", "k1", []byte("z"), original, time.Hour); err != nil {
		t.Fatal(err)
	}
	if _, err := q.Enqueue(testTenant, "k2", []byte("a"), original, time.Hour); err != nil {
		t.Fatal(err)
	}
	snap := q.Snapshot()
	if len(snap) != 2 {
		t.Fatalf("snapshot size = %d, want 2", len(snap))
	}
	if snap[0].Tenant != testTenant || snap[1].Tenant != "z-tenant" {
		t.Fatalf("snapshot not tenant-ordered: %s then %s", snap[0].Tenant, snap[1].Tenant)
	}
	// Mutating a snapshot must not affect queue state.
	snap[0].Payload[0] = 0xFF
	if q.Message(snap[0].Tenant, snap[0].Key).Payload[0] != 'a' {
		t.Fatal("snapshot is not a defensive copy")
	}
}

func TestCalendarVersionAndEnqueueWithoutCalendar(t *testing.T) {
	q, _ := newVirtualQueue(t, time.Date(2026, time.June, 15, 0, 0, 0, 0, time.UTC))
	if v := q.CalendarVersion("ghost"); v != 0 {
		t.Fatalf("missing tenant version = %d, want 0", v)
	}
	_, err := q.Enqueue("ghost", "k", nil,
		NewLocalClock(NewDate(2026, time.June, 15), 9, 0, 0, 0), time.Hour)
	if !errors.Is(err, ErrNoCalendar) {
		t.Fatalf("enqueue without calendar: err=%v, want ErrNoCalendar", err)
	}
	if _, err := q.PublishCalendar(nil); !errors.Is(err, ErrNoCalendar) {
		t.Fatalf("publish nil calendar: err=%v, want ErrNoCalendar", err)
	}
}

// TestSchedule_OvernightWindowHitsPreviousDay covers the branch where an
// early-morning instant falls inside the window opened by the prior business
// day (the positive side of the overnight logic).
func TestSchedule_OvernightWindowHitsPreviousDay(t *testing.T) {
	cal := newTestCalendar(t, 1, NewWindow(22, 0, 0, 2, 0, 0))
	// Mon 01:00 local is inside the window that opened Sunday... but Sunday is
	// not a business day, so it must instead wait for Monday's own window.
	r, err := cal.Schedule(NewLocalClock(NewDate(2026, time.June, 15), 1, 0, 0, 0), 24*time.Hour)
	if err != nil {
		t.Fatalf("Schedule: %v", err)
	}
	if r.BusinessDate != NewDate(2026, time.June, 15) {
		t.Fatalf("business date = %s, want Monday owner 06-15", r.BusinessDate)
	}

	// Tuesday 01:00 local IS inside Monday's overnight window (both weekdays).
	r2, err := cal.Schedule(NewLocalClock(NewDate(2026, time.June, 16), 1, 0, 0, 0), 6*time.Hour)
	if err != nil {
		t.Fatalf("Schedule Tue 01:00: %v", err)
	}
	if r2.BusinessDate != NewDate(2026, time.June, 15) {
		t.Fatalf("business date = %s, want previous business day 06-15", r2.BusinessDate)
	}
	// Tue 01:00 local (+5h) -> 20:00 UTC Mon; the instant is inside the
	// window so it is kept rather than moved to the window start.
	want := time.Date(2026, time.June, 15, 20, 0, 0, 0, time.UTC)
	if !r2.Instant.Equal(want) {
		t.Fatalf("instant = %s, want %s", r2.Instant, want)
	}
}

// TestReplay_InvalidTransitions covers the remaining audit branches:
// settlement outside a lease, dispatch after a terminal state and unknown
// event types.
func TestReplay_InvalidTransitions(t *testing.T) {
	base := int64(1)
	ev := func(typ EventType, attempt int, attemptID AttemptID, fence int64) Event {
		e := Event{Seq: base, Type: typ, Tenant: "t", Key: "k",
			Attempt: attempt, AttemptID: attemptID, Fence: fence}
		base++
		return e
	}
	enq := ev(EvEnqueued, 0, "", 0)
	disp := ev(EvDispatched, 1, "t:k#1", 10)
	ack := ev(EvAcked, 1, "t:k#1", 10)
	// Dispatch after terminal ack.
	redisp := ev(EvDispatched, 1, "t:k#1", 11)

	res, err := Replay([]Event{enq, disp, ack, redisp})
	if err == nil {
		t.Fatal("expected invalid-transition anomaly for redispatch")
	}
	var sawTerminalDispatch bool
	for _, a := range res.Anomalies {
		if a.Kind == AnomalyInvalidTransition {
			sawTerminalDispatch = true
		}
	}
	if !sawTerminalDispatch {
		t.Fatalf("anomalies = %+v", res.Anomalies)
	}

	// Settlement while not leased.
	base = 1
	enq2 := ev(EvEnqueued, 0, "", 0)
	strayAck := ev(EvAcked, 1, "t:k#1", 5)
	res2, err := Replay([]Event{enq2, strayAck})
	if err == nil {
		t.Fatal("expected anomaly for ack without lease")
	}
	var sawSettleNotLeased bool
	for _, a := range res2.Anomalies {
		if a.Kind == AnomalyInvalidTransition {
			sawSettleNotLeased = true
		}
	}
	if !sawSettleNotLeased {
		t.Fatalf("anomalies = %+v", res2.Anomalies)
	}

	// Unknown event type is treated as an orphan-ish anomaly.
	base = 1
	enq3 := ev(EvEnqueued, 0, "", 0)
	weird := ev(EventType("mystery"), 1, "t:k#1", 0)
	res3, err := Replay([]Event{enq3, weird})
	if err == nil {
		t.Fatal("expected anomaly for unknown event type")
	}
	var sawUnknown bool
	for _, a := range res3.Anomalies {
		if a.Kind == AnomalyOrphanEvent {
			sawUnknown = true
		}
	}
	if !sawUnknown {
		t.Fatalf("anomalies = %+v", res3.Anomalies)
	}
}

func TestEventStringAndReplayAnomalyError(t *testing.T) {
	e := Event{Seq: 7, Type: EvAcked, Tenant: "t", Key: "k", Attempt: 2,
		AttemptID: "t:k#2", Fence: 3, CalendarV: 1, Reason: "r"}
	if s := e.String(); s == "" || s[0] != '#' {
		t.Fatalf("unexpected event string: %q", s)
	}
	a := ReplayAnomaly{Seq: 1, Kind: AnomalyFenceMismatch, Tenant: "t", Key: "k", Detail: "d"}
	if a.Error() == "" {
		t.Fatal("expected non-empty anomaly error")
	}
}

func TestNewQueueDefaultsClockAndDispatchNGuards(t *testing.T) {
	q := NewQueue(nil)
	if _, ok := q.clock.(SystemClock); !ok {
		t.Fatal("nil clock should default to SystemClock")
	}
	if _, _, err := q.DispatchN("w", time.Minute, 0); err != nil {
		t.Fatalf("DispatchN with max<=0 should be a no-op, got %v", err)
	}
}

func TestDateAndLocalClockHelpers(t *testing.T) {
	d := NewDate(2026, time.January, 31)
	if got := d.AddDays(1); got != NewDate(2026, time.February, 1) {
		t.Fatalf("AddDays rollover = %s", got)
	}
	l := NewLocalClock(d, 1, 2, 3, 4).WithFold(1)
	if l.Fold != 1 || l.String() == "" {
		t.Fatalf("local clock helper failed: %+v", l)
	}
	r := Resolve{Kind: ResolveGap}
	if r.String() == "" {
		t.Fatal("resolve string empty")
	}
}
