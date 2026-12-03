// Package wsteal provides a deterministic, explicitly stepped model of a
// work-stealing double-ended queue.
//
// The deque has two ends with different owners:
//
//   - the owner end ("bottom", tracked by hi) is used by a single owner
//     goroutine for LIFO push and pop;
//   - the steal end ("top", tracked by lo) is used by any number of workers
//     that steal the oldest task.
//
// A steal is split into three replayable phases:
//
//  1. BeginSteal reads the two cursors (lo and hi) and pins the generation
//     of the backing array with a lease.
//  2. Ticket.ReadSlot reads the slot at the captured position.  The read
//     may observe a task that is later removed, or a slot that is later
//     reused after the logical positions wrap around.
//  3. Ticket.Commit validates the read against the current state, claims
//     the task, and releases the lease.  Exactly one of an owner pop and a
//     thief commit can claim the last task; the loser may start a new
//     steal and retry.
//
// When the owner pushes into a full deque the model grows the capacity,
// copies the surviving tasks into a fresh array, and retires the old
// generation.  Storage of a retired generation is only released after the
// last ticket that started against it has left (commit or abort), so an
// in-flight steal may still be holding the old array.
//
// The model performs no concurrent execution itself: every operation
// advances a step counter and appends to a deterministic event log, which
// lets tests replay a specific interleaving by simply calling methods in
// order.
package wsteal

import "fmt"

const minCapacity = 2

// Task is a unit of work stored in the deque.  Tasks are identified by ID;
// the model never stores the same task object twice.
type Task struct {
	ID    int
	Value string

	claimed bool
}

// String implements fmt.Stringer.
func (t Task) String() string { return fmt.Sprintf("Task(%d,%q)", t.ID, t.Value) }

// Claimed reports whether the stored task object has already been handed
// out by a pop or a successful steal.
func (t Task) Claimed() bool { return t.claimed }

// Outcome is the result of committing a steal.
type Outcome int

const (
	// OutcomeNone is the sentinel used in events that are not commits.
	OutcomeNone Outcome = -1
	// OutcomeStolen means the thief returned the task.
	OutcomeStolen Outcome = 0
	// OutcomeEmpty means the cursor read observed an empty deque; nothing
	// was read and the ticket is finished.
	OutcomeEmpty Outcome = 1
	// OutcomeConflict means another operation won the task, the steal
	// cursor moved, or the slot was recycled.  The ticket is finished and
	// the thief should start a new steal to retry.
	OutcomeConflict Outcome = 2
	// OutcomeRetired means the ticket was already finished.
	OutcomeRetired Outcome = 3
	// OutcomeNotReady means Commit was called before ReadSlot; the ticket
	// remains open and ReadSlot may still be called.
	OutcomeNotReady Outcome = 4
)

var outcomeNames = [...]string{
	"stolen",
	"empty",
	"conflict",
	"retired",
	"not-ready",
}

// String implements fmt.Stringer.
func (o Outcome) String() string {
	if o >= 0 && int(o) < len(outcomeNames) {
		return outcomeNames[o]
	}
	return fmt.Sprintf("Outcome(%d)", int(o))
}

// EventKind classifies an entry of the deterministic event log.
type EventKind int

const (
	EventPush EventKind = iota
	EventPop
	EventGrow
	EventStealBegin
	EventStealRead
	EventStealCommit
	EventStealAbort
	EventRelease
)

var eventKindNames = [...]string{
	"push",
	"pop",
	"grow",
	"steal-begin",
	"steal-read",
	"steal-commit",
	"steal-abort",
	"release",
}

// String implements fmt.Stringer.
func (k EventKind) String() string {
	if k >= 0 && int(k) < len(eventKindNames) {
		return eventKindNames[k]
	}
	return fmt.Sprintf("EventKind(%d)", int(k))
}

// Event records one replayable step of the model.
type Event struct {
	Step    int
	Kind    EventKind
	Gen     int // generation the operation acted on
	PrevGen int // source generation for a growth, otherwise -1
	Pos     int // logical position in the generation, -1 if none
	Slot    int // slot index in the backing array, -1 if none
	TaskID  int // task involved, -1 if none
	Outcome Outcome
}

// String implements fmt.Stringer.
func (e Event) String() string {
	s := fmt.Sprintf("step=%d %-12s gen=%d", e.Step, e.Kind, e.Gen)
	if e.PrevGen >= 0 {
		s += fmt.Sprintf(" prev=%d", e.PrevGen)
	}
	if e.Pos >= 0 {
		s += fmt.Sprintf(" pos=%d", e.Pos)
	}
	if e.Slot >= 0 {
		s += fmt.Sprintf(" slot=%d", e.Slot)
	}
	if e.TaskID >= 0 {
		s += fmt.Sprintf(" task=%d", e.TaskID)
	}
	if e.Outcome != OutcomeNone {
		s += " " + e.Outcome.String()
	}
	return s
}

// SlotInfo is a read-only view of one slot of a generation.
type SlotInfo struct {
	Index   int
	Pos     int // logical position, -1 if the slot is empty
	TaskID  int // -1 if the slot is empty
	Claimed bool
}

// GenInfo is a read-only view of one generation of storage.
type GenInfo struct {
	No       int
	Capacity int
	Lo       int
	Hi       int
	Size     int
	Leases   int
	Frozen   bool
	Released bool
	Slots    []SlotInfo // nil once the generation has been released
}

// Stats is a snapshot of the model counters.
type Stats struct {
	Pushes              int
	Pops                int
	EmptyPops           int
	StealBegins         int
	StealReads          int
	Steals              int
	EmptySteals         int
	Conflicts           int
	Aborts              int
	Growths             int
	GenerationsReleased int
	PeakLeases          int
	PeakLiveGenerations int
}

type slot struct {
	task *Task
	pos  int
}

type generation struct {
	no       int
	capacity int
	slots    []*slot
	mask     int
	lo       int
	hi       int
	leases   int
	frozen   bool
	released bool
}

func (g *generation) size() int { return g.hi - g.lo }

func (g *generation) full() bool { return g.size() == g.capacity }

func (g *generation) clear(pos int) {
	g.slots[pos&g.mask] = &slot{pos: -1}
}

type ticketState struct {
	gen      *generation
	loRead   int
	hiRead   int
	pos      int
	slotIdx  int
	read     bool
	empty    bool
	cand     *Task
	finished bool
}

// Ticket is a handle to one in-flight steal.  A ticket pins the generation
// it started on until it is committed or aborted.
type Ticket struct {
	d  *Deque
	ts *ticketState
}

// GenNo reports the generation the ticket started on.
func (tk Ticket) GenNo() int { return tk.ts.gen.no }

// LoRead reports the steal-end cursor observed by BeginSteal.
func (tk Ticket) LoRead() int { return tk.ts.loRead }

// HiRead reports the owner-end cursor observed by BeginSteal.
func (tk Ticket) HiRead() int { return tk.ts.hiRead }

// Pos reports the logical position the ticket will try to claim; -1 if
// the deque was empty when the ticket started.
func (tk Ticket) Pos() int { return tk.ts.pos }

// Slot reports the slot index the ticket will read; -1 if empty.
func (tk Ticket) Slot() int { return tk.ts.slotIdx }

// Read reports whether ReadSlot has been called.
func (tk Ticket) Read() bool { return tk.ts.read }

// Finished reports whether the ticket has been committed or aborted.
func (tk Ticket) Finished() bool { return tk.ts.finished }

// Candidate is the task observed by ReadSlot.  It is only a snapshot: the
// slot may empty out or be reused before Commit, which is why Commit
// revalidates identity, position and the claimed flag.
type Candidate struct {
	Gen  int
	Pos  int
	Slot int

	task *Task
}

// HasTask reports whether the slot held a task at read time.
func (c Candidate) HasTask() bool { return c.task != nil }

// TaskID reports the ID of the observed task, or -1.
func (c Candidate) TaskID() int {
	if c.task == nil {
		return -1
	}
	return c.task.ID
}

// Task returns a copy of the observed task.
func (c Candidate) Task() (Task, bool) {
	if c.task == nil {
		return Task{}, false
	}
	return *c.task, true
}

// String implements fmt.Stringer.
func (c Candidate) String() string {
	if c.task == nil {
		return fmt.Sprintf("Candidate(gen=%d,pos=%d,slot=%d,empty)", c.Gen, c.Pos, c.Slot)
	}
	return fmt.Sprintf("Candidate(gen=%d,pos=%d,slot=%d,%s)", c.Gen, c.Pos, c.Slot, c.task)
}

type options struct {
	capacity int
}

// Option configures a Deque.
type Option func(*options)

// WithCapacity sets the initial capacity.  Values below 2 are raised to 2,
// and non-powers of two are rounded up.
func WithCapacity(n int) Option {
	return func(o *options) { o.capacity = n }
}

// Deque is the deterministic work-stealing deque model.
type Deque struct {
	gen     *generation
	gens    []*generation
	nextGen int
	step    int
	live    int
	stats   Stats
	history []Event
}

// New creates a deque.  The default initial capacity is 2.
func New(opts ...Option) *Deque {
	var o options
	for _, opt := range opts {
		opt(&o)
	}
	d := &Deque{}
	d.gen = d.newGen(normalizeCapacity(o.capacity))
	return d
}

func normalizeCapacity(n int) int {
	if n < minCapacity {
		n = minCapacity
	}
	capacity := minCapacity
	for capacity < n {
		capacity <<= 1
	}
	return capacity
}

func (d *Deque) newGen(capacity int) *generation {
	g := &generation{
		no:       d.nextGen,
		capacity: capacity,
		slots:    make([]*slot, capacity),
		mask:     capacity - 1,
	}
	d.nextGen++
	d.gens = append(d.gens, g)
	d.live++
	if d.live > d.stats.PeakLiveGenerations {
		d.stats.PeakLiveGenerations = d.live
	}
	return g
}

func (d *Deque) append(e Event) {
	d.history = append(d.history, e)
}

// Step reports the number of operations replayed so far.
func (d *Deque) Step() int { return d.step }

// Len reports the number of tasks currently in the deque.
func (d *Deque) Len() int { return d.gen.size() }

// Capacity reports the capacity of the current backing array.
func (d *Deque) Capacity() int { return d.gen.capacity }

// GenerationNo reports the number of the current generation.
func (d *Deque) GenerationNo() int { return d.gen.no }

// Stats returns a snapshot of the counters.
func (d *Deque) Stats() Stats { return d.stats }

// History returns a copy of the event log.
func (d *Deque) History() []Event {
	out := make([]Event, len(d.history))
	copy(out, d.history)
	return out
}

// ResetHistory drops the event log.  The step counter is unaffected.
func (d *Deque) ResetHistory() { d.history = nil }

// Gen returns a read-only view of a generation.  The second result is
// false if no generation with that number exists.  Released generations
// keep their existence known but expose no slots.
func (d *Deque) Gen(no int) (GenInfo, bool) {
	var g *generation
	for _, candidate := range d.gens {
		if candidate.no == no {
			g = candidate
			break
		}
	}
	if g == nil {
		return GenInfo{}, false
	}
	info := GenInfo{
		No:       g.no,
		Capacity: g.capacity,
		Lo:       g.lo,
		Hi:       g.hi,
		Size:     g.size(),
		Leases:   g.leases,
		Frozen:   g.frozen,
		Released: g.released,
	}
	if g.released {
		return info, true
	}
	info.Slots = make([]SlotInfo, g.capacity)
	for i := range info.Slots {
		info.Slots[i] = SlotInfo{Index: i, Pos: -1, TaskID: -1}
		if e := g.slots[i]; e != nil && e.task != nil {
			info.Slots[i].Pos = e.pos
			info.Slots[i].TaskID = e.task.ID
			info.Slots[i].Claimed = e.task.claimed
		}
	}
	return info, true
}

// LiveGenerations returns the numbers of generations whose storage is
// still allocated, in creation order.
func (d *Deque) LiveGenerations() []int {
	var out []int
	for _, g := range d.gens {
		if !g.released {
			out = append(out, g.no)
		}
	}
	return out
}

// ReleasedGenerations returns the numbers of generations whose storage has
// been released, in release order.
func (d *Deque) ReleasedGenerations() []int {
	var out []int
	for _, g := range d.gens {
		if g.released {
			out = append(out, g.no)
		}
	}
	return out
}

// Push stores a task at the owner (bottom) end.  It grows the backing
// array when the deque is full.
func (d *Deque) Push(t Task) {
	d.step++
	g := d.gen
	if g.full() {
		g = d.grow()
	}
	pos := g.hi
	idx := pos & g.mask
	g.slots[idx] = &slot{task: &t, pos: pos}
	g.hi++
	d.stats.Pushes++
	d.append(Event{
		Step: d.step, Kind: EventPush, Gen: g.no,
		PrevGen: -1, Pos: pos, Slot: idx, TaskID: t.ID, Outcome: OutcomeNone,
	})
}

// Pop removes the newest task from the owner end.  It returns false when
// the deque is empty.
func (d *Deque) Pop() (Task, bool) {
	d.step++
	g := d.gen
	if g.hi <= g.lo {
		d.stats.EmptyPops++
		d.append(Event{
			Step: d.step, Kind: EventPop, Gen: g.no,
			PrevGen: -1, Pos: g.lo, Slot: -1, TaskID: -1, Outcome: OutcomeNone,
		})
		return Task{}, false
	}
	pos := g.hi - 1
	idx := pos & g.mask
	e := g.slots[idx]
	if e == nil || e.task == nil {
		// Defensive: an occupied range must contain a task.  Treat an
		// inconsistent slot as already drained rather than returning a
		// zero task.
		g.hi = pos
		d.stats.EmptyPops++
		d.append(Event{
			Step: d.step, Kind: EventPop, Gen: g.no,
			PrevGen: -1, Pos: pos, Slot: idx, TaskID: -1, Outcome: OutcomeNone,
		})
		return Task{}, false
	}
	t := *e.task
	e.task.claimed = true
	t.claimed = false
	g.clear(pos)
	g.hi--
	d.stats.Pops++
	d.append(Event{
		Step: d.step, Kind: EventPop, Gen: g.no,
		PrevGen: -1, Pos: pos, Slot: idx, TaskID: t.ID, Outcome: OutcomeNone,
	})
	return t, true
}

func (d *Deque) grow() *generation {
	old := d.gen
	old.frozen = true
	capacity := old.capacity * 2
	ng := d.newGen(capacity)
	n := old.size()
	for i := 0; i < n; i++ {
		src := old.slots[(old.lo+i)&old.mask]
		if src == nil || src.task == nil {
			continue
		}
		ng.slots[i] = &slot{task: src.task, pos: i}
	}
	ng.lo = 0
	ng.hi = n
	d.gen = ng
	d.stats.Growths++
	d.append(Event{
		Step: d.step, Kind: EventGrow, Gen: ng.no,
		PrevGen: old.no, Pos: n, Slot: -1, TaskID: -1, Outcome: OutcomeNone,
	})
	if old.leases == 0 {
		d.release(old)
	}
	return ng
}

func (d *Deque) release(g *generation) {
	if g.released {
		return
	}
	g.released = true
	g.slots = nil
	d.live--
	d.stats.GenerationsReleased++
	d.append(Event{
		Step: d.step, Kind: EventRelease, Gen: g.no,
		PrevGen: -1, Pos: -1, Slot: -1, TaskID: -1, Outcome: OutcomeNone,
	})
}

// BeginSteal performs the cursor-read phase of a steal: it snapshots lo
// and hi and takes a lease on the current generation.
func (d *Deque) BeginSteal() Ticket {
	d.step++
	g := d.gen
	g.leases++
	if g.leases > d.stats.PeakLeases {
		d.stats.PeakLeases = g.leases
	}
	ts := &ticketState{
		gen:     g,
		loRead:  g.lo,
		hiRead:  g.hi,
		pos:     -1,
		slotIdx: -1,
	}
	if ts.loRead < ts.hiRead {
		ts.pos = ts.loRead
		ts.slotIdx = ts.pos & g.mask
	} else {
		ts.empty = true
	}
	d.stats.StealBegins++
	d.append(Event{
		Step: d.step, Kind: EventStealBegin, Gen: g.no,
		PrevGen: -1, Pos: ts.pos, Slot: ts.slotIdx, TaskID: -1, Outcome: OutcomeNone,
	})
	return Ticket{d: d, ts: ts}
}

// ReadSlot performs the slot-read phase.  It returns false if the ticket
// observed an empty deque, was already read, or is already finished.
func (tk Ticket) ReadSlot() (Candidate, bool) {
	d, ts := tk.d, tk.ts
	if ts.finished || ts.read || ts.empty {
		return Candidate{}, false
	}
	d.step++
	ts.read = true
	e := ts.gen.slots[ts.slotIdx]
	cand := Candidate{Gen: ts.gen.no, Pos: ts.pos, Slot: ts.slotIdx}
	cand.task = nil
	if e != nil {
		cand.task = e.task
	}
	ts.cand = cand.task
	d.stats.StealReads++
	taskID := -1
	if cand.task != nil {
		taskID = cand.task.ID
	}
	d.append(Event{
		Step: d.step, Kind: EventStealRead, Gen: ts.gen.no,
		PrevGen: -1, Pos: ts.pos, Slot: ts.slotIdx, TaskID: taskID, Outcome: OutcomeNone,
	})
	return cand, true
}

// Commit performs the commit phase: it validates the slot read against the
// current state, claims the task if it is still available at the steal
// end, and releases the ticket's lease.  On OutcomeConflict the caller may
// start a new steal and retry.
func (tk Ticket) Commit() (Task, Outcome) {
	d, ts := tk.d, tk.ts
	if ts.finished {
		return Task{}, OutcomeRetired
	}
	if ts.empty {
		d.step++
		d.stats.EmptySteals++
		out := OutcomeEmpty
		d.append(Event{
			Step: d.step, Kind: EventStealCommit, Gen: ts.gen.no,
			PrevGen: -1, Pos: ts.pos, Slot: ts.slotIdx, TaskID: -1, Outcome: out,
		})
		d.releaseLease(ts)
		return Task{}, out
	}
	if !ts.read {
		return Task{}, OutcomeNotReady
	}
	d.step++

	out := OutcomeConflict
	var t Task
	if ts.cand != nil && !ts.cand.claimed {
		if d.claim(ts) {
			snapshot := *ts.cand
			snapshot.claimed = false
			t = snapshot
			out = OutcomeStolen
		}
	}
	switch out {
	case OutcomeStolen:
		d.stats.Steals++
	case OutcomeConflict:
		d.stats.Conflicts++
	}
	taskID := -1
	if ts.cand != nil {
		taskID = ts.cand.ID
	}
	d.append(Event{
		Step: d.step, Kind: EventStealCommit, Gen: ts.gen.no,
		PrevGen: -1, Pos: ts.pos, Slot: ts.slotIdx, TaskID: taskID, Outcome: out,
	})
	d.releaseLease(ts)
	return t, out
}

// claim revalidates the ticket's candidate and removes it from the
// current generation.  It returns false if the task was already handed
// out, the steal-end cursor moved, or the slot was recycled with a
// different task (the wraparound ABA case).
func (d *Deque) claim(ts *ticketState) bool {
	g := d.gen
	if g == ts.gen {
		// The steal end may not have moved, and the slot must still hold
		// the very same task object at the very same logical position.
		// The position test rejects a recycled slot after wraparound; the
		// pointer test rejects a different task that landed in the slot.
		// Pushes above the claim point are harmless.
		if g.lo != ts.loRead || g.hi <= g.lo {
			return false
		}
		e := g.slots[ts.pos&g.mask]
		if e == nil || e.task != ts.cand || e.pos != ts.pos {
			return false
		}
		ts.cand.claimed = true
		g.clear(ts.pos)
		g.lo++
		return true
	}

	// The backing array was replaced while the ticket was in flight.  The
	// candidate is valid only if the same task object survived the copy
	// and is still the oldest task in the current generation.
	pos := -1
	for p := g.lo; p < g.hi; p++ {
		e := g.slots[p&g.mask]
		if e != nil && e.task == ts.cand {
			pos = p
			break
		}
	}
	if pos < 0 || pos != g.lo {
		return false
	}
	ts.cand.claimed = true
	g.clear(pos)
	g.lo++
	return true
}

func (d *Deque) releaseLease(ts *ticketState) {
	if ts.finished {
		return
	}
	ts.finished = true
	if ts.gen.leases > 0 {
		ts.gen.leases--
	}
	if ts.gen != d.gen && ts.gen.leases == 0 {
		d.release(ts.gen)
	}
}

// Abort abandons a ticket without claiming anything.  It is a no-op for a
// finished ticket.
func (tk Ticket) Abort() {
	d, ts := tk.d, tk.ts
	if ts.finished {
		return
	}
	d.step++
	d.stats.Aborts++
	d.append(Event{
		Step: d.step, Kind: EventStealAbort, Gen: ts.gen.no,
		PrevGen: -1, Pos: ts.pos, Slot: ts.slotIdx, TaskID: -1, Outcome: OutcomeNone,
	})
	d.releaseLease(ts)
}
