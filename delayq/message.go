package delayq

import (
	"fmt"
	"time"
)

// TenantID identifies an isolated tenant namespace.
type TenantID string

// IdemKey is the caller-supplied idempotency key, unique within a tenant.
type IdemKey string

// WorkerID identifies a consumer process.
type WorkerID string

// AttemptID is the deterministic identity of one dispatch attempt. It is
// derived from the idempotency key and a monotonic attempt counter, so a
// returned message always produces a visibly new attempt on redispatch while
// the very first dispatch keeps its initial identity forever.
type AttemptID string

// makeAttemptID derives the attempt identity. Attempt numbers start at 1.
func makeAttemptID(tenant TenantID, key IdemKey, attempt int) AttemptID {
	return AttemptID(fmt.Sprintf("%s:%s#%d", tenant, key, attempt))
}

// State is the lifecycle state of a message.
type State string

const (
	// StateQueued: waiting for its dispatch instant (initial or rescheduled).
	StateQueued State = "queued"
	// StateLeased: handed to a worker; lease not yet settled.
	StateLeased State = "leased"
	// StateAcked: terminal, confirmed by a worker.
	StateAcked State = "acked"
	// StateExpired: terminal, could not be placed within the lateness bound.
	StateExpired State = "expired"
)

// Message is the full persisted record of one queued payload.
type Message struct {
	Tenant          TenantID
	Key             IdemKey
	Payload         []byte
	OriginalLocal   LocalClock // original local moment, carried forever
	MaxLate         time.Duration
	CalendarVersion int // calendar version governing current scheduling

	State State

	Attempt        int       // number of the current/last attempt (>=1 once scheduled)
	CurrentAttempt AttemptID // identity of the outstanding/last attempt
	DispatchAt     time.Time // absolute instant the queue may hand it out
	BusinessDate   Date

	Lease *Lease // non-nil while State == StateLeased

	CreatedAt time.Time
	UpdatedAt time.Time
}

// Lease is the exclusive, time-bounded claim a worker holds over an attempt.
type Lease struct {
	Attempt   AttemptID
	AttemptNo int
	Fence     int64 // monotonically increasing per lease grant
	Worker    WorkerID
	GrantedAt time.Time
	ExpiresAt time.Time
}

// ExpiredAt reports whether the lease is past its deadline at instant now.
func (l *Lease) ExpiredAt(now time.Time) bool { return !l.ExpiresAt.After(now) }

// clone returns a defensive copy of the message (payload slice is copied).
func (m *Message) clone() *Message {
	cp := *m
	if m.Payload != nil {
		cp.Payload = append([]byte(nil), m.Payload...)
	}
	if m.Lease != nil {
		l := *m.Lease
		cp.Lease = &l
	}
	return &cp
}

// AttemptRef is supplied by workers when settling an attempt. All three
// components must match the outstanding lease or settlement is refused.
type AttemptRef struct {
	Tenant  TenantID
	Key     IdemKey
	Attempt AttemptID
	Fence   int64
	Worker  WorkerID
}
