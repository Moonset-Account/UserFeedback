package delayq

import "errors"

// Sentinel errors returned by queue operations.
var (
	// ErrNotFound is returned when no message matches the identity given to
	// an acknowledgement, nack or preemption call.
	ErrNotFound = errors.New("delayq: message not found")
	// ErrWrongState is returned when a settlement (ack/nack/preempt) targets
	// a message that is not currently leased.
	ErrWrongState = errors.New("delayq: message is not leased")
	// ErrLeaseExpired is returned when a worker's lease has already ended.
	ErrLeaseExpired = errors.New("delayq: lease expired")
	// ErrFenceMismatch is returned when the supplied fencing token does not
	// match the token of the currently outstanding lease.
	ErrFenceMismatch = errors.New("delayq: fencing token mismatch")
	// ErrAttemptMismatch is returned when the settlement references an
	// attempt that is no longer (or not yet) the outstanding one.
	ErrAttemptMismatch = errors.New("delayq: attempt id mismatch")
	// ErrNoCalendar means the tenant has no published calendar to schedule
	// against.
	ErrNoCalendar = errors.New("delayq: no calendar published for tenant")
	// ErrCalendarConflict means a new calendar version is not strictly newer
	// than the tenant's current version, or changes the zone identity.
	ErrCalendarConflict = errors.New("delayq: calendar version conflict")
	// ErrExpired means no dispatch window exists within the acceptable
	// lateness bound; the message is moved to the expired terminal state.
	ErrExpired = errors.New("delayq: message outside acceptable lateness window")
	// ErrNoReadyMessage reports that Dispatch found nothing eligible.
	ErrNoReadyMessage = errors.New("delayq: no ready message")
)
