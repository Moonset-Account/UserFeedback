package mailbox

import (
	"errors"
)

var (
	// ErrScanClosed reports that a scan already removed its matching message
	// and can no longer be stepped or reconfigured.
	ErrScanClosed = errors.New("mailbox: scan already took a message")

	// ErrScanCanceled reports that a scan was canceled and can no longer be
	// stepped or reconfigured.
	ErrScanCanceled = errors.New("mailbox: scan was canceled")

	// ErrWaiterClosed reports that a waiter already took a message or was
	// canceled.
	ErrWaiterClosed = errors.New("mailbox: waiter already took a message or was canceled")
)

// ScanStatus is the lifecycle state of a Scan.
type ScanStatus int

const (
	// ScanActive means the scan may still be stepped or reconfigured.
	ScanActive ScanStatus = iota
	// ScanTaken means the scan removed a matching message and is finished.
	ScanTaken
	// ScanCanceled means the scan was canceled without taking anything further.
	ScanCanceled
)

// StepReason explains why a Step call returned what it did.
type StepReason string

const (
	// StepMatched means the step removed a matching message.
	StepMatched StepReason = "matched"
	// StepBudgetExhausted means the step examined exactly its budget while
	// messages remain at or after the cursor. The scan stays active.
	StepBudgetExhausted StepReason = "budget-exhausted"
	// StepQueueExhausted means the step reached the tail of the queue without a
	// match. Messages appended later are examined by a later step. The scan
	// stays active.
	StepQueueExhausted StepReason = "queue-exhausted"
	// StepClosed means the scan was already finished or canceled; nothing was
	// examined and the mailbox was not modified.
	StepClosed StepReason = "closed"
)

// StepInfo is the result of one Scan.Step call. Remaining is a complete,
// defensive snapshot of the mailbox as it was when the step returned.
type StepInfo struct {
	Reason        StepReason
	Examined      int     // messages examined by this step
	TotalExamined int     // messages examined by the scan so far
	Cursor        uint64  // sequence number the next examination starts at
	Taken         bool    // whether a message was removed by this step
	Message       Message // the removed message, valid when Taken
	Pattern       string  // earliest-declared matching pattern, valid when Taken
	Remaining     []Message
}

// Scan is one pausable selective-receive attempt. It holds a cursor expressed
// as a sequence-number watermark: messages examined and passed over are not
// examined again on a normal continuation. Replacing the patterns rewinds the
// cursor over the messages still stored in the mailbox, so previously skipped
// messages become eligible again.
//
// A Scan is bound to the mailbox that created it. Its methods take the
// mailbox lock; concurrent appends, scans, and waiter deliveries are all
// serialized.
type Scan struct {
	mailbox   *Mailbox
	patterns  []Pattern
	cursorSeq uint64
	status    ScanStatus
	examined  int
}

// Status returns the current state of the scan.
func (s *Scan) Status() ScanStatus {
	s.mailbox.mu.Lock()
	defer s.mailbox.mu.Unlock()
	return s.status
}

// Patterns returns a defensive copy of the patterns currently in effect.
func (s *Scan) Patterns() []Pattern {
	s.mailbox.mu.Lock()
	defer s.mailbox.mu.Unlock()
	return copyPatterns(s.patterns)
}

// Examined returns how many messages the scan has examined in total.
func (s *Scan) Examined() int {
	s.mailbox.mu.Lock()
	defer s.mailbox.mu.Unlock()
	return s.examined
}

// Cursor returns the sequence number at which the next examination will start.
func (s *Scan) Cursor() uint64 {
	s.mailbox.mu.Lock()
	defer s.mailbox.mu.Unlock()
	return s.cursorSeq
}

// SetPatterns replaces the scan's pattern list, in declaration priority order,
// and rewinds the cursor to the oldest message currently stored. Messages that
// an earlier step skipped are therefore examined again and may become
// takeable under the new patterns. It returns ErrScanClosed if the scan already
// took a message and ErrScanCanceled if it was canceled; in both cases the
// mailbox is unchanged.
func (s *Scan) SetPatterns(patterns ...Pattern) error {
	s.mailbox.mu.Lock()
	defer s.mailbox.mu.Unlock()
	switch s.status {
	case ScanTaken:
		return ErrScanClosed
	case ScanCanceled:
		return ErrScanCanceled
	}
	s.patterns = copyPatterns(patterns)
	s.cursorSeq = s.mailbox.rewindSeqLocked()
	return nil
}

// Cancel abandons the scan. Messages already taken by the scan stay taken;
// everything else is untouched. Stepping a canceled scan returns
// ErrScanCanceled, and canceling twice also returns ErrScanCanceled.
func (s *Scan) Cancel() error {
	s.mailbox.mu.Lock()
	defer s.mailbox.mu.Unlock()
	switch s.status {
	case ScanTaken:
		return ErrScanClosed
	case ScanCanceled:
		return ErrScanCanceled
	}
	s.status = ScanCanceled
	return nil
}

// Step advances the scan by at most maxMessages examinations in enqueue order.
// A negative maxMessages means "unlimited"; zero examines nothing.
//
// When a match is found, the matching message is removed and StepInfo carries
// it with the name of the earliest-declared matching pattern. Non-matching
// messages are never moved or removed. If the budget runs out first the scan
// stays active and StepInfo.Reason says why it paused; Step may be called
// again, including after appends.
//
// Stepping a scan that already took a message returns ErrScanClosed; stepping
// a canceled scan returns ErrScanCanceled. In both cases StepInfo.Reason is
// StepClosed and Examined is zero.
func (s *Scan) Step(maxMessages int) (StepInfo, error) {
	m := s.mailbox
	m.mu.Lock()
	defer m.mu.Unlock()

	info := StepInfo{Cursor: s.cursorSeq, Remaining: m.snapshotLocked()}
	switch s.status {
	case ScanTaken:
		info.Reason = StepClosed
		return info, ErrScanClosed
	case ScanCanceled:
		info.Reason = StepClosed
		return info, ErrScanCanceled
	}

	examined, msg, pattern, taken := m.scanTake(s.patterns, &s.cursorSeq, maxMessages)
	s.examined += examined
	info.Examined = examined
	info.TotalExamined = s.examined

	if taken {
		s.status = ScanTaken
		info.Reason = StepMatched
		info.Taken = true
		info.Message = msg
		info.Pattern = pattern
	} else if m.firstAtOrAfter(s.cursorSeq) < 0 {
		info.Reason = StepQueueExhausted
	} else {
		info.Reason = StepBudgetExhausted
	}

	info.Cursor = s.cursorSeq
	info.Remaining = m.snapshotLocked()
	return info, nil
}

// Receive runs a scan to completion: it examines until it takes a message or
// reaches the tail of the queue, and returns the taken message or false.
//
// All patterns passed to Receive are declared in argument order.
func (m *Mailbox) Receive(patterns ...Pattern) (Message, string, bool) {
	m.mu.Lock()
	defer m.mu.Unlock()
	cursor := uint64(1)
	_, msg, pattern, taken := m.scanTake(patterns, &cursor, -1)
	return msg, pattern, taken
}

// Waiters returns the still-pending waiters in registration order. Waiters that
// took a message or were canceled are not included.
func (m *Mailbox) Waiters() []*Waiter {
	m.mu.Lock()
	defer m.mu.Unlock()
	out := make([]*Waiter, len(m.waiters))
	copy(out, m.waiters)
	return out
}

// Deliver runs one delivery pass. Waiters are visited in registration order,
// regardless of when they became satisfiable. Each pending waiter examines the
// mailbox from its head using its own patterns; the first match in enqueue
// order is removed for it. Because removals take effect immediately, a later
// waiter in the same pass sees only the messages left by earlier waiters.
//
// Waiters that cannot match anything stay pending and keep their registration
// position for future passes. A Delivery is reported for every waiter served,
// including the remaining mailbox immediately after that removal.
func (m *Mailbox) Deliver() []Delivery {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.deliverLocked()
}

// AppendAndDeliver appends one message and then runs a delivery pass, losing no
// wakeup between the append and the pass.
func (m *Mailbox) AppendAndDeliver(body string) (Message, []Delivery) {
	m.mu.Lock()
	defer m.mu.Unlock()
	msg := m.appendLocked(body)
	return msg, m.deliverLocked()
}

func (m *Mailbox) deliverLocked() []Delivery {
	waiters := m.waiters
	var out []Delivery
	for _, w := range waiters {
		if w.status != WaiterPending {
			continue
		}
		cursor := uint64(1)
		examined, msg, pattern, taken := m.scanTake(w.patterns, &cursor, -1)
		if !taken {
			continue
		}
		w.status = WaiterTaken
		w.message = msg
		w.pattern = pattern
		out = append(out, Delivery{
			Waiter:         w,
			WaiterID:       w.id,
			Message:        msg,
			Pattern:        pattern,
			Reason:         StepMatched,
			Examined:       examined,
			RemainingAfter: m.snapshotLocked(),
		})
	}

	keep := make([]*Waiter, 0, len(waiters))
	for _, w := range waiters {
		if w.status == WaiterPending {
			keep = append(keep, w)
		}
	}
	m.waiters = keep
	return out
}
