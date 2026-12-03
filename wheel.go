// Package timerkit implements a hierarchical timing wheel driven exclusively by
// an explicit virtual clock. Time is measured in abstract integer ticks; the
// wheel never starts a goroutine and never reads a wall clock.
//
// The structure combines:
//
//   - a hierarchy of timing-wheel levels (16 buckets per level; every level
//     spans 16 ticks of the level below), which guarantees that a deadline more
//     than one full revolution of level 0 away cannot appear on level 0 early;
//   - an intrusive FIFO list per bucket, which preserves registration order
//     among all tasks sharing the same absolute tick;
//   - a min-heap of currently non-empty buckets, which lets Advance jump over
//     arbitrarily many empty ticks in time proportional to the buckets that
//     actually fire instead of the number of ticks crossed.
package timerkit

import (
	"container/heap"
	"errors"
	"sync"
)

// ErrInvalidHandle is returned by Cancel/Reschedule when the handle does not
// identify a live registration. A zero-value handle, an unknown handle and a
// handle whose registration has already been cancelled all report it.
var ErrInvalidHandle = errors.New("timerkit: invalid or stale timer handle")

// Callback is invoked when a task's deadline tick is reached. Callbacks run
// synchronously inside Advance, in deadline order and, within one tick, in
// registration order. A callback may call Cancel, Reschedule or Register on the
// owning wheel, including on the handle that is currently firing.
type Callback func(now uint64)

const (
	// logBuckets is log2 of the number of buckets on every wheel level.
	// Level 0 therefore holds bucketBits ticks per revolution, level 1 holds
	// bucketBits^2, and so on.
	logBuckets = 4
	bucketBits = 1 << logBuckets
	bucketMask = bucketBits - 1
	// maxLevel is the highest usable level. With 16 buckets per level, levels
	// 0..16 cover the full 64-bit tick range: the top level spans 16^16 = 2^64
	// ticks with single-tick buckets, so even deadlines near math.MaxUint64
	// stay distinct and are never merged by coarse top-level granularity.
	maxLevel = 16
)

// Handle is the stable, opaque identity of a registration. Handles carry a
// globally unique, monotonically increasing id: reusing a bucket slot for a new
// registration never makes an old handle resolve to it. The zero value is not
// a valid handle.
type Handle struct {
	id uint64
	w  *Wheel
}

// ID returns the stable numeric identity of the handle. Zero means the handle
// is the zero value and has never been returned by Register.
func (h Handle) ID() uint64 { return h.id }

// Valid reports whether h is a handle that could be live (it does not report
// whether the registration has since been cancelled).
func (h Handle) Valid() bool { return h.w != nil && h.id != 0 }

// Cancel removes the registration identified by h. It is safe to call inside
// the task's own callback: doing so cancels the next periodic firing, while
// the currently running firing simply completes. It returns
// ErrInvalidHandle for unknown, zero-value or already cancelled handles.
func (h Handle) Cancel() error {
	w := h.w
	if w == nil || h.id == 0 {
		return ErrInvalidHandle
	}
	w.lock()
	err := w.cancelLocked(h.id)
	w.unlock()
	return err
}

// Reschedule changes the absolute tick at which the registration next fires to
// deadline. A periodic task keeps its period and continues to rearm from the
// new deadline afterwards. Rescheduling a live task is also permitted from
// inside its own callback. It returns ErrInvalidHandle for handles that are
// not live.
func (h Handle) Reschedule(deadline uint64) error {
	w := h.w
	if w == nil || h.id == 0 {
		return ErrInvalidHandle
	}
	w.lock()
	err := w.rescheduleIDLocked(h.id, deadline)
	w.unlock()
	return err
}

// entry is one registration. Entries double as nodes of an intrusive
// doubly-linked list, so removing a cancelled task from its bucket is O(1) and
// bucket order stays exactly the registration order.
type entry struct {
	id       uint64
	deadline uint64
	period   uint64 // 0 means one-shot
	cb       Callback
	b        *bucket
	prev     *entry
	next     *entry
	// firing is true while the entry's callback is on the stack. Cancelling
	// such an entry only suppresses its (periodic) rearm; the current firing
	// finishes normally.
	firing bool
	dead   bool
}

// bucket groups every entry whose deadline maps onto the same bucket of one
// level. For level 0, expiration is exactly the tick at which its entries
// fire; higher-level buckets cascade on that tick instead.
type bucket struct {
	level      int
	expiration uint64
	seq        uint64 // monotonic heap-enqueue order, used as a stable tie-break
	head       *entry
	tail       *entry
	// queued means the bucket is present (or about to be present) in the heap.
	queued bool
	// servicing means the bucket has been popped from the heap and is being
	// drained or cascaded. Entries inserted into a servicing level-0 bucket
	// (for example same-tick tasks born inside a callback) must not enqueue it
	// again; the in-progress drain reaches them through the list.
	servicing bool
	index     int // heap index managed by bucketHeap
}

func (b *bucket) empty() bool { return b.head == nil }

// pushBack appends e, preserving FIFO/registration order within the bucket.
func (b *bucket) pushBack(e *entry) {
	e.b = b
	e.prev = b.tail
	e.next = nil
	if b.tail != nil {
		b.tail.next = e
	} else {
		b.head = e
	}
	b.tail = e
}

// unlink removes e from its bucket. It is a no-op if e is not linked.
func (b *bucket) unlink(e *entry) {
	if e.b != b {
		return
	}
	if e.prev != nil {
		e.prev.next = e.next
	} else if b.head == e {
		b.head = e.next
	}
	if e.next != nil {
		e.next.prev = e.prev
	} else if b.tail == e {
		b.tail = e.prev
	}
	e.b = nil
	e.prev = nil
	e.next = nil
}

// removeAll detaches and returns every entry in FIFO order, leaving the bucket
// empty and ready to leave the heap.
func (b *bucket) removeAll() []*entry {
	out := make([]*entry, 0)
	e := b.head
	for e != nil {
		next := e.next
		out = append(out, e)
		e.b = nil
		e.prev = nil
		e.next = nil
		e = next
	}
	b.head = nil
	b.tail = nil
	return out
}

// bucketHeap orders non-empty buckets by expiration; buckets expiring on the
// same tick are ordered with the higher level first (so cascading finishes
// before the level-0 bucket for that tick fires), and buckets tied on both
// fields keep their monotonic enqueue sequence, which makes same-tick firing
// order exactly the registration/enqueue order regardless of how a jump
// interleaves cascade-created buckets with pre-existing ones.
type bucketHeap []*bucket

func (h bucketHeap) Len() int { return len(h) }
func (h bucketHeap) Less(i, j int) bool {
	if h[i].expiration != h[j].expiration {
		return h[i].expiration < h[j].expiration
	}
	if h[i].level != h[j].level {
		return h[i].level > h[j].level
	}
	return h[i].seq < h[j].seq
}
func (h bucketHeap) Swap(i, j int) {
	h[i], h[j] = h[j], h[i]
	h[i].index = i
	h[j].index = j
}
func (h *bucketHeap) Push(x any) {
	b := x.(*bucket)
	b.index = len(*h)
	*h = append(*h, b)
}
func (h *bucketHeap) Pop() any {
	old := *h
	n := len(old)
	b := old[n-1]
	old[n-1] = nil
	b.index = -1
	*h = old[:n-1]
	return b
}

// Wheel is a hierarchical timing wheel advanced by an explicit virtual clock.
// It is safe to call its methods (and handle methods) from inside a callback,
// because the internal mutex is re-entrant on the single goroutine that runs
// Advance. Using one Wheel from several goroutines concurrently still requires
// external synchronisation; the reentrancy count is not a concurrency device.
type Wheel struct {
	mu sync.Mutex
	// depth counts nested lock acquisitions made from within a callback, so
	// those calls are re-entrant rather than self-deadlocking.
	depth int
	now   uint64
	// slots[l] maps a wheel slot index to the bucket that currently owns that
	// slot. Buckets belonging to an elapsed revolution detach from the map but
	// stay reachable through the heap until popped, after which they are
	// garbage collected; entries always retain a direct pointer to their own
	// bucket, so stale buckets can never touch newer registrations.
	slots         [maxLevel + 1]map[int]*bucket
	heap          bucketHeap
	entries       map[uint64]*entry
	nextID        uint64
	nextBucketSeq uint64
	visited       uint64
}

// New creates a wheel whose virtual clock starts at tick start.
func New(start uint64) *Wheel {
	w := &Wheel{
		now:     start,
		entries: make(map[uint64]*entry),
		nextID:  1,
	}
	w.heap = make(bucketHeap, 0)
	heap.Init(&w.heap)
	return w
}

// lock acquires the wheel's mutex, counting nested acquisitions made from
// within a callback so those calls are re-entrant rather than self-deadlocking.
func (w *Wheel) lock() {
	if w.depth == 0 {
		w.mu.Lock()
	}
	w.depth++
}

// unlock releases one nesting level and only unlocks the mutex once the
// outermost public call unwinds.
func (w *Wheel) unlock() {
	w.depth--
	if w.depth == 0 {
		w.mu.Unlock()
	}
}

// Now returns the wheel's current virtual tick, i.e. the tick reached by the
// last Advance (or the start tick before any advance).
func (w *Wheel) Now() uint64 {
	w.lock()
	t := w.now
	w.unlock()
	return t
}

// Pending returns the number of live registrations, including tasks scheduled
// at a future tick.
func (w *Wheel) Pending() int {
	w.lock()
	n := len(w.entries)
	w.unlock()
	return n
}

// VisitedBuckets returns the number of non-empty buckets actually popped from
// the heap during the most recent Advance call. Jumping across a million
// empty ticks without any work therefore reports zero; every cascade bucket
// and every firing bucket that still held live entries when popped counts once.
func (w *Wheel) VisitedBuckets() uint64 {
	w.lock()
	n := w.visited
	w.unlock()
	return n
}

// Register schedules cb to fire at the absolute tick deadline. If period is
// non-zero the task rearms itself at deadline+period, deadline+2*period, ...
// until cancelled; period 0 creates a one-shot task. A deadline at or before
// the current tick fires during the next Advance.
//
// The returned handle is stable and unique for the lifetime of the
// registration; reusing bucket slots never aliases an old handle.
func (w *Wheel) Register(deadline, period uint64, cb Callback) Handle {
	if cb == nil {
		panic("timerkit: nil callback")
	}
	w.lock()
	h := w.registerLocked(deadline, period, cb)
	w.unlock()
	return h
}

func (w *Wheel) registerLocked(deadline, period uint64, cb Callback) Handle {
	id := w.nextID
	w.nextID++
	e := &entry{
		id:       id,
		deadline: deadline,
		period:   period,
		cb:       cb,
	}
	w.entries[id] = e
	w.insertLocked(e)
	return Handle{id: id, w: w}
}

// levelFor reports the wheel level that must hold a task expiring at deadline
// relative to the current virtual tick. Deadlines inside level 0's current
// span return 0 and fire when their tick is reached. The diff formulation
// (rather than comparing deadline with an interval end) avoids uint64 overflow
// near the top of the tick range.
func (w *Wheel) levelFor(deadline uint64) int {
	if deadline <= w.now {
		return 0
	}
	diff := deadline - w.now
	// Level l spans 16^(l+1) ticks; the smallest level whose span exceeds diff
	// holds the task, so anything beyond one level-0 revolution cannot land on
	// level 0 and therefore cannot fire early.
	span := uint64(bucketBits) // level 0 span
	level := 0
	for level < maxLevel && diff >= span {
		span <<= logBuckets
		level++
	}
	return level
}

// bucketAt returns the bucket that currently owns the (level, slot) pair for
// expiration, creating one when the slot is free. A slot whose bucket still
// waits in the heap from an earlier revolution yields a brand new bucket: the
// stale bucket keeps its old expiration, remains ordered in the heap and is
// skipped when popped, so reusing a slot can never let an old handle reach a
// newer registration.
func (w *Wheel) bucketAt(level int, expiration uint64) *bucket {
	bits := uint(level) * logBuckets
	var slot int
	switch {
	case bits == 0:
		slot = int(expiration & bucketMask)
	case bits >= 64:
		// Shifting by 64 is undefined; the top level's slots are the four
		// most significant bits of the tick.
		slot = int(expiration >> 60)
	default:
		slot = int((expiration >> bits) & bucketMask)
	}
	return w.bucketForSlot(level, slot, expiration)
}

// bucketForSlot resolves a bucket for a resolved (level, slot, expiration).
//
//   - An exact same-expiration match is always reused, so every entry sharing
//     a deadline accumulates in one bucket and keeps registration order.
//   - A bucket that is currently being serviced stays the owner of its slot
//     for its own expiration: entries with that same expiration (including
//     same-tick tasks born inside a callback) join it and are reached by the
//     in-progress drain, while entries at a different expiration get a fresh
//     heap-bound bucket so they can never be stranded in the drained bucket.
//   - A bucket still queued from an earlier revolution likewise yields a fresh
//     bucket; the stale one keeps its old expiration in the heap and is simply
//     skipped when popped. Reusing a slot can therefore never let an old
//     handle reach a newer registration.
func (w *Wheel) bucketForSlot(level, slot int, expiration uint64) *bucket {
	if w.slots[level] == nil {
		w.slots[level] = make(map[int]*bucket)
	}
	if b, ok := w.slots[level][slot]; ok && b.expiration == expiration {
		return b
	}
	b := &bucket{level: level, expiration: expiration, index: -1}
	w.slots[level][slot] = b
	return b
}

// insertLocked places e on the bucket dictated by its deadline and the current
// tick, enqueueing the bucket in the heap if it just became non-empty. An
// entry that joins a bucket already being serviced is not enqueued again: the
// ongoing level-0 drain reaches it through the list, or (for higher levels) it
// is re-inserted as part of the current cascade.
func (w *Wheel) insertLocked(e *entry) {
	level := w.levelFor(e.deadline)
	// A bucket covers ticks sharing the upper bits above the level's own
	// bits. Build the upper-bit mask without shifting a 1 into bit 64, which
	// would silently overflow at the top of the uint64 range.
	bits := uint(level) * logBuckets
	expiration := e.deadline
	switch {
	case bits == 0:
		// level 0: every tick is its own bucket.
	case bits >= 64:
		// Top level: a bucket is a single tick, so the expiration is the
		// deadline itself.
	default:
		expiration = e.deadline &^ (^uint64(0) >> (64 - bits))
	}
	b := w.bucketAt(level, expiration)
	b.pushBack(e)
	if !b.queued && !b.servicing {
		b.queued = true
		b.seq = w.nextBucketSeq
		w.nextBucketSeq++
		heap.Push(&w.heap, b)
	}
}

func (w *Wheel) cancelLocked(id uint64) error {
	e, ok := w.entries[id]
	if !ok {
		return ErrInvalidHandle
	}
	delete(w.entries, id)
	if e.firing {
		// The current callback completes; the dead flag suppresses rearm.
		e.dead = true
		return nil
	}
	if e.b != nil {
		e.b.unlink(e)
	}
	return nil
}

func (w *Wheel) rescheduleIDLocked(id uint64, deadline uint64) error {
	e, ok := w.entries[id]
	if !ok {
		return ErrInvalidHandle
	}
	if deadline < w.now {
		// A deadline in the past is overdue and fires on the current tick
		// during the next Advance, matching registration semantics.
		deadline = w.now
	}
	if e.b != nil {
		e.b.unlink(e)
	}
	e.deadline = deadline
	e.dead = false
	w.insertLocked(e)
	return nil
}

// Advance moves the virtual clock to tick target (which must not be earlier
// than the current tick) and fires every due task. Firing order is:
//
//  1. ascending deadline tick;
//  2. within one tick, registration order (including tasks registered for that
//     same tick from inside a callback, which go to the bucket's tail).
//
// It returns the number of non-empty buckets actually visited along the way
// (cascade buckets and firing buckets that still held live entries); the same
// number is available via VisitedBuckets until the next Advance. Empty regions
// of the tick space are skipped through the bucket heap without per-tick work.
func (w *Wheel) Advance(target uint64) uint64 {
	w.lock()
	defer w.unlock()

	w.visited = 0
	if target <= w.now {
		return 0
	}

	for w.heap.Len() > 0 {
		b := w.heap[0]
		if b.expiration > target {
			break
		}
		heap.Pop(&w.heap)
		b.queued = false
		if b.empty() {
			// Every entry was cancelled while the bucket waited in the heap,
			// or this is a stale bucket whose slot was reused: no work here.
			continue
		}
		w.visited++
		// The clock visibly reaches each visited bucket's tick, including
		// intermediate cascade ticks even when the jump is very large.
		if b.expiration > w.now {
			w.now = b.expiration
		}
		b.servicing = true
		if b.level > 0 {
			w.cascadeLocked(b)
		} else {
			w.fireBucketLocked(b)
		}
		b.servicing = false
	}

	if target > w.now {
		w.now = target
	}
	return w.visited
}

// cascadeLocked redistributes a higher-level bucket's entries onto lower
// levels (and eventually level 0) according to the now-current tick. The
// entries are detached into a local snapshot first, so re-inserting one entry
// can never overwrite or strand the bucket that still holds the remaining
// snapshot entries.
func (w *Wheel) cascadeLocked(b *bucket) {
	entries := b.removeAll()
	// Detach the emptied, servicing bucket from its slot before re-inserting:
	// every entry now lives in the local slice, so no registration can lose
	// its bucket through a slot replacement, and a fresh bucket may take the
	// slot for the new revolution.
	w.clearSlotOwner(b)
	for _, e := range entries {
		// Cancelled entries are unlinked eagerly and never appear here; every
		// remaining entry is re-inserted relative to the now-current tick.
		w.insertLocked(e)
	}
}

// clearSlotOwner removes b from its slot map only while that slot still points
// at b. A bucket created for a newer revolution is left untouched.
func (w *Wheel) clearSlotOwner(b *bucket) {
	m := w.slots[b.level]
	if m == nil {
		return
	}
	bits := uint(b.level) * logBuckets
	var slot int
	switch {
	case bits == 0:
		slot = int(b.expiration & bucketMask)
	case bits >= 64:
		slot = int(b.expiration >> 60)
	default:
		slot = int((b.expiration >> bits) & bucketMask)
	}
	if m[slot] == b {
		delete(m, slot)
	}
}

// fireBucketLocked drains a level-0 bucket in FIFO order. Entries appended to
// the bucket while draining (same-tick tasks registered from callbacks) are
// reached through the list tail and fire in the same tick.
func (w *Wheel) fireBucketLocked(b *bucket) {
	for {
		e := b.head
		if e == nil {
			return
		}
		b.unlink(e)
		w.fireOneLocked(e)
	}
}

func (w *Wheel) fireOneLocked(e *entry) {
	e.firing = true
	e.cb(w.now)
	e.firing = false

	if e.dead {
		// Cancelled from inside the callback (or just before firing).
		return
	}
	if e.period != 0 {
		// Periodic rearm from the tick the clock actually reached. Using the
		// firing tick (rather than the stale stored deadline) keeps an overdue
		// first firing from re-entering a past bucket and firing repeatedly.
		// If the callback itself rescheduled the entry, its explicit deadline
		// wins and the period simply continues from there.
		if e.b == nil {
			e.deadline = w.now + e.period
			w.insertLocked(e)
		}
		return
	}
	// One-shot: a self-reschedule from the callback re-links the entry, in
	// which case it stays live; otherwise it is finished.
	if e.b == nil {
		delete(w.entries, e.id)
	}
}
