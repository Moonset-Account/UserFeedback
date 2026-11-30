package delayq

import (
	"fmt"
	"time"
)

// EventType enumerates the entries written to the queue's append-only log.
type EventType string

const (
	// EvEnqueued: a new message entered the queue.
	EvEnqueued EventType = "enqueued"
	// EvScheduled: a queued message got (re)computed dispatch coordinates.
	// Reason is "initial", "reclaim" or "recalendar".
	EvScheduled EventType = "scheduled"
	// EvDispatched: a queued message was handed to a worker under a lease.
	EvDispatched EventType = "dispatched"
	// EvAcked: a worker confirmed an outstanding attempt.
	EvAcked EventType = "acked"
	// EvNacked: a worker returned an attempt for a fresh scheduling round.
	EvNacked EventType = "nacked"
	// EvReclaimed: an expired lease was taken back by the queue.
	EvReclaimed EventType = "reclaimed"
	// EvPreempted: an active lease was explicitly cancelled (e.g. worker
	// shutdown) and the message returned to the queue.
	EvPreempted EventType = "preempted"
	// EvExpired: no business window exists within the lateness bound.
	EvExpired EventType = "expired"
	// EvCalendarPublished: a new calendar version became effective.
	EvCalendarPublished EventType = "calendar_published"
)

// Event is one immutable log entry. Every state transition of the queue is
// described by exactly one event, which makes mid-stream recovery auditable.
type Event struct {
	Seq        int64
	At         time.Time
	Type       EventType
	Tenant     TenantID
	Key        IdemKey
	Attempt    int
	AttemptID  AttemptID
	Fence      int64
	Worker     WorkerID
	CalendarV  int
	DispatchAt time.Time
	Reason     string
	Note       string
}

func (e Event) String() string {
	return fmt.Sprintf("#%d %s tenant=%s key=%s attempt=%d(%s) fence=%d v=%d reason=%s",
		e.Seq, e.Type, e.Tenant, e.Key, e.Attempt, e.AttemptID, e.Fence, e.CalendarV, e.Reason)
}
