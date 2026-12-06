package mailbox

import (
	"fmt"
)

// WaiterStatus is the lifecycle state of a Waiter.
type WaiterStatus int

const (
	// WaiterPending means the waiter is registered and waiting for delivery.
	WaiterPending WaiterStatus = iota
	// WaiterTaken means a delivery pass served the waiter.
	WaiterTaken
	// WaiterCanceled means the waiter was canceled before being served.
	WaiterCanceled
)

// Waiter is a registered selective receive. Waiters are stored in the mailbox
// and served by Mailbox.Deliver in registration order. A Waiter is bound to the
// mailbox that created it.
type Waiter struct {
	mailbox  *Mailbox
	id       uint64
	patterns []Pattern
	status   WaiterStatus
	message  Message
	pattern  string
}

// NewWaiter registers a waiter whose patterns are declared in argument order.
// The waiter is pending until a delivery pass serves it or it is canceled.
func (m *Mailbox) NewWaiter(patterns ...Pattern) *Waiter {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.nextWaiterID++
	w := &Waiter{
		mailbox:  m,
		id:       m.nextWaiterID,
		patterns: copyPatterns(patterns),
		status:   WaiterPending,
	}
	m.waiters = append(m.waiters, w)
	return w
}

// ID returns the waiter's registration sequence number, starting at 1. Lower
// IDs were registered earlier and are served earlier in a delivery pass.
func (w *Waiter) ID() uint64 { return w.id }

// Status returns the waiter's current lifecycle state.
func (w *Waiter) Status() WaiterStatus {
	w.mailbox.mu.Lock()
	defer w.mailbox.mu.Unlock()
	return w.status
}

// Patterns returns a defensive copy of the waiter's patterns.
func (w *Waiter) Patterns() []Pattern {
	w.mailbox.mu.Lock()
	defer w.mailbox.mu.Unlock()
	return copyPatterns(w.patterns)
}

// SetPatterns replaces the waiter's patterns while it is still pending. A
// pending waiter always scans the mailbox from its head on the next delivery
// pass, so messages skipped before the replacement are eligible again. It
// returns ErrWaiterClosed if the waiter was already served or canceled.
func (w *Waiter) SetPatterns(patterns ...Pattern) error {
	w.mailbox.mu.Lock()
	defer w.mailbox.mu.Unlock()
	if w.status != WaiterPending {
		return ErrWaiterClosed
	}
	w.patterns = copyPatterns(patterns)
	return nil
}

// Cancel removes a pending waiter from its registration position without
// taking any message. It returns ErrWaiterClosed if the waiter was already
// served or canceled.
func (w *Waiter) Cancel() error {
	w.mailbox.mu.Lock()
	defer w.mailbox.mu.Unlock()
	switch w.status {
	case WaiterTaken:
		return ErrWaiterClosed
	case WaiterCanceled:
		return ErrWaiterClosed
	}
	w.status = WaiterCanceled
	m := w.mailbox
	for i, pending := range m.waiters {
		if pending == w {
			copy(m.waiters[i:], m.waiters[i+1:])
			m.waiters[len(m.waiters)-1] = nil
			m.waiters = m.waiters[:len(m.waiters)-1]
			break
		}
	}
	return nil
}

// Result returns the message the waiter took and the name of the
// earliest-declared matching pattern. Ok is false while the waiter is pending
// or if it was canceled.
func (w *Waiter) Result() (msg Message, pattern string, ok bool) {
	w.mailbox.mu.Lock()
	defer w.mailbox.mu.Unlock()
	if w.status != WaiterTaken {
		return Message{}, "", false
	}
	return w.message, w.pattern, true
}

// Delivery describes one waiter served by a delivery pass. Reason is always
// StepMatched. RemainingAfter is a complete snapshot of the mailbox immediately
// after that waiter's removal and before any later waiter in the pass is
// examined.
type Delivery struct {
	Waiter         *Waiter
	WaiterID       uint64
	Message        Message
	Pattern        string
	Reason         StepReason
	Examined       int
	RemainingAfter []Message
}

// String renders a one-line trace of the delivery useful for tests and logs.
func (d Delivery) String() string {
	return fmt.Sprintf("waiter %d took %s via %q, examined %d, %d remaining",
		d.WaiterID, d.Message, d.Pattern, d.Examined, len(d.RemainingAfter))
}
