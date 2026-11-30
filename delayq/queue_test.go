package delayq

import (
	"errors"
	"testing"
	"time"
)

func newVirtualQueue(t *testing.T, start time.Time) (*Queue, *VirtualClock) {
	t.Helper()
	vc := NewVirtualClock(start)
	return NewQueue(vc), vc
}

func mustPublish(t *testing.T, q *Queue, version int, window Window, holidays ...Date) *Calendar {
	t.Helper()
	cal := newTestCalendar(t, version, window, holidays...)
	if _, err := q.PublishCalendar(cal); err != nil {
		t.Fatalf("PublishCalendar v%d: %v", version, err)
	}
	return cal
}

func eventTypes(evs []Event) []EventType {
	out := make([]EventType, len(evs))
	for i, e := range evs {
		out[i] = e.Type
	}
	return out
}

func countEvents(evs []Event, kind EventType) int {
	n := 0
	for _, e := range evs {
		if e.Type == kind {
			n++
		}
	}
	return n
}

func TestEnqueueAndDispatchLifecycle(t *testing.T) {
	start := time.Date(2026, time.June, 15, 0, 0, 0, 0, time.UTC)
	q, vc := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(9, 0, 0, 18, 0, 0))

	original := NewLocalClock(NewDate(2026, time.June, 15), 10, 0, 0, 0) // 05:00 UTC
	if _, err := q.Enqueue(testTenant, "order-1", []byte("p"), original, time.Hour); err != nil {
		t.Fatalf("Enqueue: %v", err)
	}

	// Not due yet.
	if _, _, err := q.Dispatch("w1", time.Minute); !errors.Is(err, ErrNoReadyMessage) {
		t.Fatalf("Dispatch before due: err=%v, want ErrNoReadyMessage", err)
	}

	vc.Advance(5 * time.Hour) // 05:00 UTC
	lease, msg, err := q.Dispatch("w1", time.Minute)
	if err != nil {
		t.Fatalf("Dispatch: %v", err)
	}
	if msg.State != StateLeased || lease.Worker != "w1" {
		t.Fatalf("unexpected lease/message: %+v / %+v", lease, msg)
	}
	wantAttempt := AttemptID("tenant-a:order-1#1")
	if lease.Attempt != wantAttempt {
		t.Fatalf("attempt id = %s, want %s", lease.Attempt, wantAttempt)
	}
	if lease.Fence <= 0 {
		t.Fatal("fencing token must be positive")
	}

	// Ack with the exact lease identity succeeds.
	ref := AttemptRef{
		Tenant: testTenant, Key: "order-1", Attempt: lease.Attempt,
		Fence: lease.Fence, Worker: "w1",
	}
	if err := q.Ack(ref); err != nil {
		t.Fatalf("Ack: %v", err)
	}
	if got := q.Message(testTenant, "order-1"); got.State != StateAcked {
		t.Fatalf("state = %s, want acked", got.State)
	}
	// Second ack must fail (terminal, no outstanding lease).
	if err := q.Ack(ref); !errors.Is(err, ErrWrongState) {
		t.Fatalf("double Ack: err=%v, want ErrWrongState", err)
	}
}

func TestEnqueueIsIdempotent(t *testing.T) {
	start := time.Date(2026, time.June, 15, 0, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(9, 0, 0, 18, 0, 0))

	original := NewLocalClock(NewDate(2026, time.June, 15), 10, 0, 0, 0)
	first, err := q.Enqueue(testTenant, "k", []byte("v1"), original, time.Hour)
	if err != nil {
		t.Fatalf("Enqueue: %v", err)
	}
	second, err := q.Enqueue(testTenant, "k", []byte("v2-ignored"), original, time.Hour)
	if err != nil {
		t.Fatalf("duplicate Enqueue: %v", err)
	}
	if first.CurrentAttempt != second.CurrentAttempt || string(second.Payload) != "v1" {
		t.Fatalf("duplicate enqueue altered record: %+v vs %+v", first, second)
	}
	if n := countEvents(q.Events(), EvEnqueued); n != 1 {
		t.Fatalf("enqueue events = %d, want 1", n)
	}
}

func TestExpiredLeaseCannotSettleAndReclaimDerivesNewAttempt(t *testing.T) {
	start := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	q, vc := newVirtualQueue(t, start)
	// All-day window so redispatch is immediately due.
	mustPublish(t, q, 1, NewWindow(0, 0, 0, 23, 59, 59))

	original := NewLocalClock(NewDate(2026, time.June, 15), 9, 0, 0, 0)
	if _, err := q.Enqueue(testTenant, "m", nil, original, 48*time.Hour); err != nil {
		t.Fatalf("Enqueue: %v", err)
	}

	lease, _, err := q.Dispatch("w1", 30*time.Second)
	if err != nil {
		t.Fatalf("Dispatch: %v", err)
	}
	staleRef := AttemptRef{
		Tenant: testTenant, Key: "m", Attempt: lease.Attempt,
		Fence: lease.Fence, Worker: "w1",
	}

	// Lease lapses; the stale worker still tries to settle attempt #1.
	vc.Advance(31 * time.Second)
	if err := q.Ack(staleRef); !errors.Is(err, ErrLeaseExpired) {
		t.Fatalf("stale Ack: err=%v, want ErrLeaseExpired", err)
	}

	rep := q.ReclaimExpired(0)
	if rep.Reclaimed != 1 {
		t.Fatalf("reclaimed = %d, want 1", rep.Reclaimed)
	}
	m := q.Message(testTenant, "m")
	if m.State != StateQueued {
		t.Fatalf("state after reclaim = %s, want queued", m.State)
	}
	if m.Attempt != 2 || m.CurrentAttempt != AttemptID("tenant-a:m#2") {
		t.Fatalf("new attempt = %d %s, want #2", m.Attempt, m.CurrentAttempt)
	}
	// The old attempt identity is now permanently un-settleable.
	if err := q.Ack(staleRef); !errors.Is(err, ErrAttemptMismatch) {
		t.Fatalf("old attempt Ack after reclaim: err=%v, want ErrAttemptMismatch", err)
	}

	// Redispatch grants a strictly larger fencing token on the new attempt.
	lease2, _, err := q.Dispatch("w2", time.Minute)
	if err != nil {
		t.Fatalf("redispatch: %v", err)
	}
	if lease2.Attempt != AttemptID("tenant-a:m#2") {
		t.Fatalf("second lease attempt = %s", lease2.Attempt)
	}
	if lease2.Fence <= lease.Fence {
		t.Fatalf("fence not monotonic: %d <= %d", lease2.Fence, lease.Fence)
	}
	// The expired worker replaying its original ref is still rejected.
	if err := q.Ack(staleRef); !errors.Is(err, ErrAttemptMismatch) {
		t.Fatalf("stale worker settle after redispatch: err=%v", err)
	}
}

func TestFencingTokenAndWorkerMismatch(t *testing.T) {
	start := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(0, 0, 0, 23, 59, 59))
	original := NewLocalClock(NewDate(2026, time.June, 15), 9, 0, 0, 0)
	if _, err := q.Enqueue(testTenant, "m", nil, original, 48*time.Hour); err != nil {
		t.Fatalf("Enqueue: %v", err)
	}
	lease, _, err := q.Dispatch("w1", time.Minute)
	if err != nil {
		t.Fatalf("Dispatch: %v", err)
	}
	base := AttemptRef{Tenant: testTenant, Key: "m", Attempt: lease.Attempt, Fence: lease.Fence, Worker: "w1"}

	badFence := base
	badFence.Fence = lease.Fence + 999
	if err := q.Ack(badFence); !errors.Is(err, ErrFenceMismatch) {
		t.Fatalf("bad fence: err=%v, want ErrFenceMismatch", err)
	}
	badWorker := base
	badWorker.Worker = "impostor"
	if err := q.Ack(badWorker); !errors.Is(err, ErrFenceMismatch) {
		t.Fatalf("bad worker: err=%v, want ErrFenceMismatch", err)
	}
	badAttempt := base
	badAttempt.Attempt = AttemptID("tenant-a:m#77")
	if err := q.Ack(badAttempt); !errors.Is(err, ErrAttemptMismatch) {
		t.Fatalf("bad attempt: err=%v, want ErrAttemptMismatch", err)
	}
	if q.Message(testTenant, "missing") != nil {
		t.Fatal("missing message lookup should fail")
	}
	if err := q.Ack(AttemptRef{Tenant: testTenant, Key: "missing"}); !errors.Is(err, ErrNotFound) {
		t.Fatalf("missing Ack: err=%v, want ErrNotFound", err)
	}
}

func TestNackDerivesNewAttemptAndReschedules(t *testing.T) {
	start := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(0, 0, 0, 23, 59, 59))
	original := NewLocalClock(NewDate(2026, time.June, 15), 9, 0, 0, 0)
	if _, err := q.Enqueue(testTenant, "n", nil, original, 72*time.Hour); err != nil {
		t.Fatalf("Enqueue: %v", err)
	}
	lease, _, err := q.Dispatch("w1", time.Minute)
	if err != nil {
		t.Fatalf("Dispatch: %v", err)
	}
	ref := AttemptRef{Tenant: testTenant, Key: "n", Attempt: lease.Attempt, Fence: lease.Fence, Worker: "w1"}
	if err := q.Nack(ref); err != nil {
		t.Fatalf("Nack: %v", err)
	}
	m := q.Message(testTenant, "n")
	if m.State != StateQueued || m.Attempt != 2 {
		t.Fatalf("after nack: state=%s attempt=%d", m.State, m.Attempt)
	}
	if m.CurrentAttempt != AttemptID("tenant-a:n#2") {
		t.Fatalf("new attempt id = %s", m.CurrentAttempt)
	}
	// Lease object is cleared while queued.
	if m.Lease != nil {
		t.Fatal("queued message must not retain a lease")
	}
}

func TestCalendarPublish_QueuedMessagesRecalculateLeasedUntouched(t *testing.T) {
	start := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(9, 0, 0, 18, 0, 0))

	original := NewLocalClock(NewDate(2026, time.June, 15), 20, 0, 0, 0) // after window
	if _, err := q.Enqueue(testTenant, "queued", nil, original, 96*time.Hour); err != nil {
		t.Fatalf("Enqueue queued: %v", err)
	}
	// A second message due now gets leased and must be immune to republish.
	if _, err := q.Enqueue(testTenant, "leased", nil,
		NewLocalClock(NewDate(2026, time.June, 15), 9, 0, 0, 0), 96*time.Hour); err != nil {
		t.Fatalf("Enqueue leased: %v", err)
	}
	lease, before, err := q.Dispatch("w1", time.Hour)
	if err != nil {
		t.Fatalf("Dispatch: %v", err)
	}
	beforeAttempt := before.CurrentAttempt
	beforeVersion := before.CalendarVersion

	// v2 inserts a holiday on 06-16 (the queued message's original target date).
	res, err := q.PublishCalendar(newTestCalendar(t, 2, NewWindow(9, 0, 0, 18, 0, 0),
		NewDate(2026, time.June, 16)))
	if err != nil {
		t.Fatalf("PublishCalendar: %v", err)
	}
	if res.Rescheduled != 1 || res.Expired != 0 {
		t.Fatalf("publish result = %+v, want 1 rescheduled", res)
	}

	queued := q.Message(testTenant, "queued")
	if queued.BusinessDate != NewDate(2026, time.June, 17) {
		t.Fatalf("queued business date = %s, want pushed to 06-17", queued.BusinessDate)
	}
	if queued.CalendarVersion != 2 {
		t.Fatalf("queued calendar version = %d, want 2", queued.CalendarVersion)
	}

	leased := q.Message(testTenant, "leased")
	if leased.State != StateLeased || leased.CurrentAttempt != beforeAttempt {
		t.Fatalf("leased identity changed: %+v", leased)
	}
	if leased.CalendarVersion != beforeVersion {
		t.Fatalf("leased message calendar version changed from %d", beforeVersion)
	}
	// Its original lease still settles even though a new calendar is active.
	ref := AttemptRef{Tenant: testTenant, Key: "leased", Attempt: lease.Attempt,
		Fence: lease.Fence, Worker: "w1"}
	if err := q.Ack(ref); err != nil {
		t.Fatalf("Ack after republish: %v", err)
	}
}

func TestCalendarPublish_ExtendedWindowCanPullEarlier(t *testing.T) {
	start := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(10, 0, 0, 18, 0, 0))
	// 09:30 local under v1 waits until 10:00 local (05:00 UTC).
	if _, err := q.Enqueue(testTenant, "ext", nil,
		NewLocalClock(NewDate(2026, time.June, 15), 9, 30, 0, 0), 24*time.Hour); err != nil {
		t.Fatalf("Enqueue: %v", err)
	}
	before := q.Message(testTenant, "ext")
	wantOld := time.Date(2026, time.June, 15, 5, 0, 0, 0, time.UTC)
	if !before.DispatchAt.Equal(wantOld) {
		t.Fatalf("v1 dispatch = %s, want %s", before.DispatchAt, wantOld)
	}

	// v2 extends the window earlier to 08:00 -> 09:30 local is now inside (04:30 UTC).
	if _, err := q.PublishCalendar(newTestCalendar(t, 2, NewWindow(8, 0, 0, 18, 0, 0))); err != nil {
		t.Fatalf("PublishCalendar: %v", err)
	}
	after := q.Message(testTenant, "ext")
	wantNew := time.Date(2026, time.June, 15, 4, 30, 0, 0, time.UTC)
	if !after.DispatchAt.Equal(wantNew) {
		t.Fatalf("v2 dispatch = %s, want %s", after.DispatchAt, wantNew)
	}
	if after.CurrentAttempt != before.CurrentAttempt {
		t.Fatal("rescheduling without dispatch must preserve attempt identity")
	}
}

func TestCalendarPublish_ExpiresWhenLatenessBoundExceeded(t *testing.T) {
	start := time.Date(2026, time.June, 13, 0, 0, 0, 0, time.UTC) // Saturday
	q, _ := newVirtualQueue(t, start)
	// v1: all-day window, weekend still skipped but Monday is within 48h.
	mustPublish(t, q, 1, NewWindow(0, 0, 0, 23, 59, 59))
	original := NewLocalClock(NewDate(2026, time.June, 13), 12, 0, 0, 0)
	if _, err := q.Enqueue(testTenant, "tight", nil, original, 48*time.Hour); err != nil {
		t.Fatalf("Enqueue: %v", err)
	}
	if got := q.Message(testTenant, "tight"); got.State != StateQueued {
		t.Fatalf("initial state = %s, want queued", got.State)
	}
	// v2 marks Monday through Wednesday as holidays: next window exceeds bound.
	holidays := []Date{
		NewDate(2026, time.June, 15), NewDate(2026, time.June, 16), NewDate(2026, time.June, 17),
	}
	res, err := q.PublishCalendar(newTestCalendar(t, 2, NewWindow(0, 0, 0, 23, 59, 59), holidays...))
	if err != nil {
		t.Fatalf("PublishCalendar: %v", err)
	}
	if res.Expired != 1 || res.Rescheduled != 0 {
		t.Fatalf("publish result = %+v, want 1 expired", res)
	}
	if got := q.Message(testTenant, "tight"); got.State != StateExpired {
		t.Fatalf("state = %s, want expired", got.State)
	}
	if n := countEvents(q.Events(), EvExpired); n != 1 {
		t.Fatalf("expired events = %d, want 1", n)
	}
}

func TestCalendarPublish_ConflictAndZoneChangeRejected(t *testing.T) {
	start := time.Date(2026, time.June, 15, 0, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	mustPublish(t, q, 2, NewWindow(9, 0, 0, 18, 0, 0))
	// Same or lower version.
	if _, err := q.PublishCalendar(newTestCalendar(t, 2, NewWindow(8, 0, 0, 18, 0, 0))); !errors.Is(err, ErrCalendarConflict) {
		t.Fatalf("same version: err=%v, want conflict", err)
	}
	if _, err := q.PublishCalendar(newTestCalendar(t, 1, NewWindow(8, 0, 0, 18, 0, 0))); !errors.Is(err, ErrCalendarConflict) {
		t.Fatalf("lower version: err=%v, want conflict", err)
	}
	// Zone identity change.
	other, err := NewCalendar(testTenant, 3, NewZone("Test/Other", time.Hour), NewWindow(9, 0, 0, 18, 0, 0))
	if err != nil {
		t.Fatalf("NewCalendar: %v", err)
	}
	if _, err := q.PublishCalendar(other); !errors.Is(err, ErrCalendarConflict) {
		t.Fatalf("zone change: err=%v, want conflict", err)
	}
}

func TestTenantIsolation(t *testing.T) {
	start := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	calA := newTestCalendar(t, 1, NewWindow(0, 0, 0, 23, 59, 59))
	calB, err := NewCalendar("tenant-b", 1, testZone(), NewWindow(0, 0, 0, 23, 59, 59))
	if err != nil {
		t.Fatalf("NewCalendar B: %v", err)
	}
	if _, err := q.PublishCalendar(calA); err != nil {
		t.Fatalf("publish A: %v", err)
	}
	if _, err := q.PublishCalendar(calB); err != nil {
		t.Fatalf("publish B: %v", err)
	}
	original := NewLocalClock(NewDate(2026, time.June, 15), 9, 0, 0, 0)
	if _, err := q.Enqueue("tenant-a", "same-key", nil, original, time.Hour); err != nil {
		t.Fatalf("enqueue A: %v", err)
	}
	if _, err := q.Enqueue("tenant-b", "same-key", nil, original, time.Hour); err != nil {
		t.Fatalf("enqueue B: %v", err)
	}
	leases, msgs, err := q.DispatchN("w1", time.Minute, 10)
	if err != nil {
		t.Fatalf("DispatchN: %v", err)
	}
	if len(leases) != 2 || len(msgs) != 2 {
		t.Fatalf("dispatched = %d/%d, want 2 each", len(leases), len(msgs))
	}
	stats := q.Stats()
	if stats.Leased != 2 || stats.Queued != 0 {
		t.Fatalf("stats = %+v", stats)
	}
	// Attempt identities embed the tenant, so equal keys never collide.
	ids := map[AttemptID]bool{}
	for _, l := range leases {
		if ids[l.Attempt] {
			t.Fatalf("duplicate attempt id across tenants: %s", l.Attempt)
		}
		ids[l.Attempt] = true
	}
}

func TestDispatchOrderingEarliestFirst(t *testing.T) {
	// 07:00 UTC: both 10:00 and 11:00 local (UTC+5) messages are due.
	start := time.Date(2026, time.June, 15, 7, 0, 0, 0, time.UTC)
	q, _ := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(0, 0, 0, 23, 59, 59))
	later := NewLocalClock(NewDate(2026, time.June, 15), 11, 0, 0, 0)   // 06:00 UTC
	earlier := NewLocalClock(NewDate(2026, time.June, 15), 10, 0, 0, 0) // 05:00 UTC
	if _, err := q.Enqueue(testTenant, "later", nil, later, 24*time.Hour); err != nil {
		t.Fatal(err)
	}
	if _, err := q.Enqueue(testTenant, "earlier", nil, earlier, 24*time.Hour); err != nil {
		t.Fatal(err)
	}
	_, first, err := q.Dispatch("w1", time.Minute)
	if err != nil {
		t.Fatal(err)
	}
	if first.Key != "earlier" {
		t.Fatalf("first dispatched = %s, want earlier", first.Key)
	}
}

func TestDSTGapMessageSchedulesAndDispatchesAtAdjustedInstant(t *testing.T) {
	// Start one minute before the adjusted gap instant (22:00 UTC Mar 8).
	start := time.Date(2026, time.March, 8, 21, 59, 0, 0, time.UTC)
	q, vc := newVirtualQueue(t, start)
	mustPublish(t, q, 1, NewWindow(0, 0, 0, 23, 59, 59))
	if _, err := q.Enqueue(testTenant, "gap", nil,
		NewLocalClock(NewDate(2026, time.March, 9), 2, 30, 0, 0), 6*time.Hour); err != nil {
		t.Fatalf("Enqueue: %v", err)
	}
	m := q.Message(testTenant, "gap")
	want := time.Date(2026, time.March, 8, 22, 0, 0, 0, time.UTC)
	if !m.DispatchAt.Equal(want) {
		t.Fatalf("dispatch = %s, want gap-adjusted %s", m.DispatchAt, want)
	}
	if _, _, err := q.Dispatch("w1", time.Minute); !errors.Is(err, ErrNoReadyMessage) {
		t.Fatalf("dispatch before adjusted instant: %v", err)
	}
	vc.Advance(time.Minute)
	lease, _, err := q.Dispatch("w1", time.Minute)
	if err != nil {
		t.Fatalf("dispatch at adjusted instant: %v", err)
	}
	if lease.Attempt != AttemptID("tenant-a:gap#1") {
		t.Fatalf("attempt = %s", lease.Attempt)
	}
}
