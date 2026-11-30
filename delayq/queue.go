package delayq

import (
	"sort"
	"sync"
	"time"
)

// PublishResult summarizes a calendar version publish.
type PublishResult struct {
	Tenant      TenantID
	Version     int
	Rescheduled int // queued messages recomputed against the new version
	Expired     int // queued messages that fell outside their lateness bound
}

// ReclaimReport summarizes an expired-lease sweep.
type ReclaimReport struct {
	Scanned   int // leased messages inspected
	Reclaimed int // expired leases returned to the queue
	Expired   int // reclaimed messages whose rescheduling exceeded MaxLate
}

// Stats is a point-in-time count of messages per lifecycle state.
type Stats struct {
	Queued, Leased, Acked, Expired int
}

// Queue is a goroutine-safe, in-memory multi-tenant delayed queue. All state
// transitions are recorded in an append-only event log; the mutex makes the
// "worker lease race vs calendar publish" interleavings deterministic at the
// API boundary while fencing tokens make stale workers unable to settle.
type Queue struct {
	mu        sync.Mutex
	clock     Clock
	calendars map[TenantID]*Calendar
	messages  map[TenantID]map[IdemKey]*Message
	events    []Event
	fenceSeq  int64
	eventSeq  int64
}

// NewQueue creates an empty queue driven by clock (pass SystemClock{} in
// production or a *VirtualClock in tests).
func NewQueue(clock Clock) *Queue {
	if clock == nil {
		clock = SystemClock{}
	}
	return &Queue{
		clock:     clock,
		calendars: make(map[TenantID]*Calendar),
		messages:  make(map[TenantID]map[IdemKey]*Message),
	}
}

// PublishCalendar makes cal the new effective calendar for its tenant.
// Queued messages are immediately rescheduled under the new version; leased
// messages keep their original dispatch identity until they are returned or
// their lease expires. A version must be strictly newer than the current one
// and must keep the same zone identity (local moments must stay comparable).
func (q *Queue) PublishCalendar(cal *Calendar) (PublishResult, error) {
	if cal == nil {
		return PublishResult{}, ErrNoCalendar
	}
	q.mu.Lock()
	defer q.mu.Unlock()

	now := q.clock.Now()
	if existing, ok := q.calendars[cal.Tenant]; ok {
		if cal.Version <= existing.Version {
			return PublishResult{}, ErrCalendarConflict
		}
		if cal.Zone.Name() != existing.Zone.Name() {
			return PublishResult{}, ErrCalendarConflict
		}
	}
	q.calendars[cal.Tenant] = cal

	res := PublishResult{Tenant: cal.Tenant, Version: cal.Version}
	q.emitLocked(Event{
		At: now, Type: EvCalendarPublished, Tenant: cal.Tenant,
		CalendarV: cal.Version, Reason: "publish",
	})

	for _, m := range q.messages[cal.Tenant] {
		if m.State != StateQueued {
			continue // leased attempts keep their initial dispatch identity
		}
		if q.rescheduleLocked(m, "recalendar") {
			res.Expired++
		} else {
			res.Rescheduled++
		}
	}
	return res, nil
}

// Enqueue registers a message. The call is idempotent per (tenant, key):
// repeating it returns the existing record unchanged. Scheduling against the
// tenant's current calendar happens immediately; if no business window opens
// within maxLate of the original instant the message is born expired.
func (q *Queue) Enqueue(tenant TenantID, key IdemKey, payload []byte, original LocalClock, maxLate time.Duration) (*Message, error) {
	q.mu.Lock()
	defer q.mu.Unlock()

	if existing, ok := q.lookupLocked(tenant, key); ok {
		return existing.clone(), nil
	}
	cal, ok := q.calendars[tenant]
	if !ok {
		return nil, ErrNoCalendar
	}

	now := q.clock.Now()
	m := &Message{
		Tenant:          tenant,
		Key:             key,
		Payload:         append([]byte(nil), payload...),
		OriginalLocal:   original,
		MaxLate:         maxLate,
		CalendarVersion: cal.Version,
		State:           StateQueued,
		CreatedAt:       now,
		UpdatedAt:       now,
	}
	if q.messages[tenant] == nil {
		q.messages[tenant] = make(map[IdemKey]*Message)
	}
	q.messages[tenant][key] = m

	q.emitLocked(Event{
		At: now, Type: EvEnqueued, Tenant: tenant, Key: key,
		CalendarV: cal.Version, Note: original.String(),
	})

	// The first attempt identity is derived before the first dispatch.
	m.Attempt = 1
	m.CurrentAttempt = makeAttemptID(tenant, key, 1)
	expired := q.rescheduleLocked(m, "initial")
	if expired {
		return m.clone(), nil
	}
	return m.clone(), nil
}

// rescheduleLocked recomputes dispatch coordinates from the message's ORIGINAL
// local moment against the tenant's current calendar. It returns true when
// the message moved to the expired terminal state. Caller holds q.mu.
func (q *Queue) rescheduleLocked(m *Message, reason string) bool {
	now := q.clock.Now()
	cal := q.calendars[m.Tenant]
	m.CalendarVersion = cal.Version
	m.UpdatedAt = now

	r, err := cal.Schedule(m.OriginalLocal, m.MaxLate)
	if err == ErrExpired {
		m.State = StateExpired
		m.Lease = nil
		q.emitLocked(Event{
			At: now, Type: EvExpired, Tenant: m.Tenant, Key: m.Key,
			Attempt: m.Attempt, AttemptID: m.CurrentAttempt,
			CalendarV: cal.Version, Reason: reason,
		})
		return true
	}
	// cal.Schedule only returns ErrExpired or a scheduling-construction error;
	// a construction error is a programming error and must not lose the event.
	if err != nil {
		panic(err)
	}
	m.State = StateQueued
	m.Lease = nil
	m.DispatchAt = r.Instant
	m.BusinessDate = r.BusinessDate
	q.emitLocked(Event{
		At: now, Type: EvScheduled, Tenant: m.Tenant, Key: m.Key,
		Attempt: m.Attempt, AttemptID: m.CurrentAttempt,
		CalendarV: cal.Version, DispatchAt: r.Instant,
		Reason: reason, Note: r.BusinessDate.String(),
	})
	return false
}

// Dispatch hands one due message to worker under a fresh lease of ttl.
// Messages are selected by earliest absolute dispatch instant.
func (q *Queue) Dispatch(worker WorkerID, ttl time.Duration) (*Lease, *Message, error) {
	q.mu.Lock()
	defer q.mu.Unlock()
	return q.dispatchLocked(worker, ttl)
}

// DispatchN hands up to max due messages to worker.
func (q *Queue) DispatchN(worker WorkerID, ttl time.Duration, max int) ([]Lease, []*Message, error) {
	if max <= 0 {
		return nil, nil, nil
	}
	q.mu.Lock()
	defer q.mu.Unlock()

	leases := make([]Lease, 0, max)
	msgs := make([]*Message, 0, max)
	for len(leases) < max {
		l, m, err := q.dispatchLocked(worker, ttl)
		if err == ErrNoReadyMessage {
			break
		}
		if err != nil {
			return leases, msgs, err
		}
		leases = append(leases, *l)
		msgs = append(msgs, m)
	}
	if len(leases) == 0 {
		return nil, nil, ErrNoReadyMessage
	}
	return leases, msgs, nil
}

func (q *Queue) dispatchLocked(worker WorkerID, ttl time.Duration) (*Lease, *Message, error) {
	now := q.clock.Now()
	candidate := q.pickDueLocked(now)
	if candidate == nil {
		return nil, nil, ErrNoReadyMessage
	}

	q.fenceSeq++
	lease := &Lease{
		Attempt:   candidate.CurrentAttempt,
		AttemptNo: candidate.Attempt,
		Fence:     q.fenceSeq,
		Worker:    worker,
		GrantedAt: now,
		ExpiresAt: now.Add(ttl),
	}
	candidate.State = StateLeased
	candidate.Lease = lease
	candidate.UpdatedAt = now

	q.emitLocked(Event{
		At: now, Type: EvDispatched, Tenant: candidate.Tenant, Key: candidate.Key,
		Attempt: candidate.Attempt, AttemptID: candidate.CurrentAttempt,
		Fence: lease.Fence, Worker: worker, CalendarV: candidate.CalendarVersion,
		DispatchAt: candidate.DispatchAt,
	})
	l := *lease
	return &l, candidate.clone(), nil
}

// pickDueLocked returns the due queued message with the earliest DispatchAt,
// breaking ties deterministically by tenant then key.
func (q *Queue) pickDueLocked(now time.Time) *Message {
	var best *Message
	for tenant, bucket := range q.messages {
		for key, m := range bucket {
			if m.State != StateQueued || m.DispatchAt.After(now) {
				continue
			}
			if best == nil || m.DispatchAt.Before(best.DispatchAt) ||
				(m.DispatchAt.Equal(best.DispatchAt) &&
					(tenant < best.Tenant || (tenant == best.Tenant && key < best.Key))) {
				best = m
			}
		}
	}
	return best
}

// Ack confirms an outstanding attempt. Expired leases, stale fencing tokens
// and stale attempt ids are all refused: an expired worker can never settle a
// newer attempt even when it races with version publishing and redispatch.
func (q *Queue) Ack(ref AttemptRef) error {
	q.mu.Lock()
	defer q.mu.Unlock()

	m, err := q.validateSettlementLocked(ref)
	if err != nil {
		return err
	}
	now := q.clock.Now()
	m.State = StateAcked
	m.Lease = nil
	m.UpdatedAt = now
	q.emitLocked(Event{
		At: now, Type: EvAcked, Tenant: ref.Tenant, Key: ref.Key,
		Attempt: m.Attempt, AttemptID: ref.Attempt, Fence: ref.Fence,
		Worker: ref.Worker, CalendarV: m.CalendarVersion,
	})
	return nil
}

// Nack returns a non-expired lease. The message is rescheduled against the
// current calendar and a distinct new attempt is derived from the same
// idempotency key, so retries are never confused with the initial dispatch.
func (q *Queue) Nack(ref AttemptRef) error {
	q.mu.Lock()
	defer q.mu.Unlock()

	m, err := q.validateSettlementLocked(ref)
	if err != nil {
		return err
	}
	now := q.clock.Now()
	q.emitLocked(Event{
		At: now, Type: EvNacked, Tenant: ref.Tenant, Key: ref.Key,
		Attempt: m.Attempt, AttemptID: ref.Attempt, Fence: ref.Fence,
		Worker: ref.Worker, CalendarV: m.CalendarVersion,
	})
	q.startNewAttemptLocked(m, "nack")
	return nil
}

// Preempt cancels an active lease (for example worker shutdown). Like Nack it
// derives a fresh attempt and reschedules against the current calendar, but
// it models an externally initiated reclaim rather than a worker return.
func (q *Queue) Preempt(ref AttemptRef) error {
	q.mu.Lock()
	defer q.mu.Unlock()

	m, err := q.validateSettlementLocked(ref)
	if err != nil {
		return err
	}
	now := q.clock.Now()
	q.emitLocked(Event{
		At: now, Type: EvPreempted, Tenant: ref.Tenant, Key: ref.Key,
		Attempt: m.Attempt, AttemptID: ref.Attempt, Fence: ref.Fence,
		Worker: ref.Worker, CalendarV: m.CalendarVersion,
	})
	q.startNewAttemptLocked(m, "preempt")
	return nil
}

// startNewAttemptLocked mints the next attempt identity from the same
// idempotency key and reschedules under the tenant's current calendar.
func (q *Queue) startNewAttemptLocked(m *Message, reason string) {
	m.Attempt++
	m.CurrentAttempt = makeAttemptID(m.Tenant, m.Key, m.Attempt)
	q.rescheduleLocked(m, reason)
}

// validateSettlementLocked centralizes lease fencing checks. Order:
// existence -> attempt identity -> state -> fencing token -> worker -> expiry.
// Attempt identity is checked before state so a worker holding a superseded
// attempt gets ErrAttemptMismatch even while the redelivered successor is
// itself leased to somebody else.
func (q *Queue) validateSettlementLocked(ref AttemptRef) (*Message, error) {
	m, ok := q.lookupLocked(ref.Tenant, ref.Key)
	if !ok {
		return nil, ErrNotFound
	}
	if ref.Attempt != m.CurrentAttempt {
		return nil, ErrAttemptMismatch
	}
	if m.State != StateLeased || m.Lease == nil {
		return nil, ErrWrongState
	}
	if ref.Fence != m.Lease.Fence || ref.Worker != m.Lease.Worker {
		return nil, ErrFenceMismatch
	}
	if m.Lease.ExpiredAt(q.clock.Now()) {
		return nil, ErrLeaseExpired
	}
	return m, nil
}

// ReclaimExpired sweeps leases whose deadline has passed. Each reclaimed
// message gets a freshly derived attempt and is rescheduled under the current
// calendar. The previous attempt can no longer be settled by its worker.
func (q *Queue) ReclaimExpired(limit int) ReclaimReport {
	q.mu.Lock()
	defer q.mu.Unlock()

	now := q.clock.Now()
	rep := ReclaimReport{}
	for _, bucket := range q.messages {
		for _, m := range bucket {
			if m.State != StateLeased || m.Lease == nil {
				continue
			}
			rep.Scanned++
			if !m.Lease.ExpiredAt(now) {
				continue
			}
			rep.Reclaimed++
			oldAttempt, oldFence := m.CurrentAttempt, m.Lease.Fence
			q.emitLocked(Event{
				At: now, Type: EvReclaimed, Tenant: m.Tenant, Key: m.Key,
				Attempt: m.Attempt, AttemptID: oldAttempt, Fence: oldFence,
				Worker: m.Lease.Worker, CalendarV: m.CalendarVersion,
			})
			m.Attempt++
			m.CurrentAttempt = makeAttemptID(m.Tenant, m.Key, m.Attempt)
			if q.rescheduleLocked(m, "reclaim") {
				rep.Expired++
			}
			if limit > 0 && rep.Reclaimed >= limit {
				return rep
			}
		}
	}
	return rep
}

func (q *Queue) lookupLocked(tenant TenantID, key IdemKey) (*Message, bool) {
	bucket, ok := q.messages[tenant]
	if !ok {
		return nil, false
	}
	m, ok := bucket[key]
	return m, ok
}

func (q *Queue) emitLocked(e Event) {
	q.eventSeq++
	e.Seq = q.eventSeq
	q.events = append(q.events, e)
}

// Events returns a defensive copy of the append-only event log.
func (q *Queue) Events() []Event {
	q.mu.Lock()
	defer q.mu.Unlock()
	out := make([]Event, len(q.events))
	copy(out, q.events)
	return out
}

// Snapshot returns defensive copies of every message, ordered by tenant/key.
func (q *Queue) Snapshot() []*Message {
	q.mu.Lock()
	defer q.mu.Unlock()

	var out []*Message
	tenants := make([]string, 0, len(q.messages))
	for t := range q.messages {
		tenants = append(tenants, string(t))
	}
	sort.Strings(tenants)
	for _, t := range tenants {
		keys := make([]string, 0, len(q.messages[TenantID(t)]))
		for k := range q.messages[TenantID(t)] {
			keys = append(keys, string(k))
		}
		sort.Strings(keys)
		for _, k := range keys {
			out = append(out, q.messages[TenantID(t)][IdemKey(k)].clone())
		}
	}
	return out
}

// Message returns a defensive copy of one message, or nil when absent.
func (q *Queue) Message(tenant TenantID, key IdemKey) *Message {
	q.mu.Lock()
	defer q.mu.Unlock()
	m, ok := q.lookupLocked(tenant, key)
	if !ok {
		return nil
	}
	return m.clone()
}

// Stats returns current lifecycle counters.
func (q *Queue) Stats() Stats {
	q.mu.Lock()
	defer q.mu.Unlock()
	var s Stats
	for _, bucket := range q.messages {
		for _, m := range bucket {
			switch m.State {
			case StateQueued:
				s.Queued++
			case StateLeased:
				s.Leased++
			case StateAcked:
				s.Acked++
			case StateExpired:
				s.Expired++
			}
		}
	}
	return s
}

// CalendarVersion returns the published calendar version of a tenant, or 0.
func (q *Queue) CalendarVersion(tenant TenantID) int {
	q.mu.Lock()
	defer q.mu.Unlock()
	if cal, ok := q.calendars[tenant]; ok {
		return cal.Version
	}
	return 0
}
