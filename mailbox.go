// Package mailbox implements a deterministic selective-receive mailbox.
//
// Messages are kept in enqueue order. A receive attempt examines messages in
// that order, removes the first message matching any configured pattern, and
// leaves non-matching messages in place. When one message matches several
// patterns, the earliest-declared matching pattern is reported as the reason.
//
// A Scan is a pausable receive attempt with a cursor. Each Step examines at
// most a caller-supplied number of messages and reports the reason for any
// wakeup together with a complete snapshot of the remaining mailbox.
//
// Waiters are registered receive attempts served in registration order. A
// single delivery pass visits them from oldest to newest; a message removed
// for an earlier waiter is already gone when a later waiter is examined.
package mailbox

import (
	"sort"
	"strconv"
	"sync"
)

// Message is an immutable value stored in a mailbox. Seq is the mailbox-wide
// enqueue sequence number assigned by Mailbox.Append: it starts at 1 and is
// strictly increasing across the lifetime of the mailbox, including messages
// that were later removed.
type Message struct {
	Seq  uint64
	Body string
}

// String renders the message as "#<seq> <quoted body>".
func (m Message) String() string {
	return "#" + strconv.FormatUint(m.Seq, 10) + " " + strconv.Quote(m.Body)
}

// Pattern is a named predicate over a message. Name is reported as the match
// reason. A nil Match never matches.
type Pattern struct {
	Name  string
	Match func(Message) bool
}

func (p Pattern) matches(m Message) bool {
	return p.Match != nil && p.Match(m)
}

func copyPatterns(in []Pattern) []Pattern {
	if len(in) == 0 {
		return nil
	}
	out := make([]Pattern, len(in))
	copy(out, in)
	return out
}

// Mailbox is a FIFO queue with selective receive. Each public operation is
// linearized by an internal mutex, so the mailbox is safe for concurrent use.
//
// Pattern predicates are invoked while that mutex is held. A predicate must be
// pure and must not call back into the mailbox, or it will deadlock.
type Mailbox struct {
	mu           sync.Mutex
	messages     []Message
	nextSeq      uint64
	waiters      []*Waiter
	nextWaiterID uint64
}

// New returns an empty mailbox.
func New() *Mailbox {
	return &Mailbox{}
}

// Append stores body as a new message at the tail of the queue and returns the
// stored message. Appending never moves or removes existing messages and never
// advances an existing scan cursor past older messages.
func (m *Mailbox) Append(body string) Message {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.appendLocked(body)
}

// AppendAll appends all bodies in argument order with one lock acquisition and
// returns the stored messages in that order.
func (m *Mailbox) AppendAll(bodies ...string) []Message {
	m.mu.Lock()
	defer m.mu.Unlock()
	out := make([]Message, 0, len(bodies))
	for _, body := range bodies {
		out = append(out, m.appendLocked(body))
	}
	return out
}

func (m *Mailbox) appendLocked(body string) Message {
	m.nextSeq++
	msg := Message{Seq: m.nextSeq, Body: body}
	m.messages = append(m.messages, msg)
	return msg
}

// Snapshot returns a defensive copy of the complete remaining mailbox in
// enqueue order.
func (m *Mailbox) Snapshot() []Message {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.snapshotLocked()
}

func (m *Mailbox) snapshotLocked() []Message {
	if len(m.messages) == 0 {
		return nil
	}
	out := make([]Message, len(m.messages))
	copy(out, m.messages)
	return out
}

// Len returns the number of messages currently in the mailbox.
func (m *Mailbox) Len() int {
	m.mu.Lock()
	defer m.mu.Unlock()
	return len(m.messages)
}

func (m *Mailbox) removeAtLocked(i int) Message {
	msg := m.messages[i]
	copy(m.messages[i:], m.messages[i+1:])
	// Drop the duplicate reference at the tail so the removed value is not
	// retained by the backing array.
	m.messages[len(m.messages)-1] = Message{}
	m.messages = m.messages[:len(m.messages)-1]
	return msg
}

// firstAtOrAfter returns the index of the first message whose sequence number
// is at least seq, or -1 if there is none. Stored messages are strictly ordered
// by sequence number.
func (m *Mailbox) firstAtOrAfter(seq uint64) int {
	i := sort.Search(len(m.messages), func(i int) bool {
		return m.messages[i].Seq >= seq
	})
	if i == len(m.messages) {
		return -1
	}
	return i
}

// rewindSeqLocked is the cursor value that re-examines every message
// currently stored in the mailbox.
func (m *Mailbox) rewindSeqLocked() uint64 {
	if len(m.messages) > 0 {
		return m.messages[0].Seq
	}
	return m.nextSeq + 1
}

// scanTake examines at most budget messages starting at *cursorSeq, in enqueue
// order. A negative budget means unlimited. On a match it removes the message,
// advances the cursor past it, and returns the matched message and the name of
// the earliest-declared matching pattern. Non-matching messages stay in place;
// the cursor advances past them so a normal continuation does not re-examine
// them unless the patterns are replaced.
func (m *Mailbox) scanTake(patterns []Pattern, cursorSeq *uint64, budget int) (examined int, msg Message, pattern string, taken bool) {
	for budget < 0 || examined < budget {
		i := m.firstAtOrAfter(*cursorSeq)
		if i < 0 {
			break
		}
		candidate := m.messages[i]
		*cursorSeq = candidate.Seq + 1
		examined++
		for _, p := range patterns {
			if p.matches(candidate) {
				m.removeAtLocked(i)
				return examined, candidate, p.Name, true
			}
		}
	}
	return examined, Message{}, "", false
}

// BeginScan starts one selective-receive attempt over the mailbox using the
// given patterns in declaration order. The attempt is lazy: no message is
// examined until Step is called. Patterns are copied; use SetPatterns to
// replace them.
func (m *Mailbox) BeginScan(patterns ...Pattern) *Scan {
	m.mu.Lock()
	defer m.mu.Unlock()
	return &Scan{
		mailbox:   m,
		patterns:  copyPatterns(patterns),
		cursorSeq: 1,
		status:    ScanActive,
	}
}
