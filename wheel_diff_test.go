package timerkit

import (
	"math/rand"
	"sort"
	"testing"
)

// event records one callback firing in observed (tick, registration) order.
type event struct {
	tick uint64
	id   uint64
}

// action models what a task does from inside its own callback. The same fixed
// action is replayed identically against both the real wheel and the naive
// reference scheduler, so the two must produce identical event streams without
// sharing any scheduling machinery.
type action struct {
	kind     int // 0 none, 1 cancel self, 2 spawn, 3 reschedule self
	relTick  int // relative offset added to the firing tick
	spawnPer uint64
	spawnAct *action // nil for a leaf spawn; pointers break the recursion
}

const (
	actNone = iota
	actCancelSelf
	actSpawn
	actReschedule
)

// refEntry is one registration in the naive reference scheduler.
type refEntry struct {
	id       uint64
	deadline uint64
	period   uint64
	dead     bool
	action   action
}

// job is one pending firing in the reference's global schedule. Jobs are
// immutable; rescheduling and cancelling invalidate a job by token rather than
// mutating it, so callbacks that schedule/cancel during a tick can never
// corrupt the ordering of jobs already being processed.
type job struct {
	tick  uint64
	seq   uint64 // global FIFO order, mirroring wheel bucket-tail insertion
	e     *refEntry
	token uint64
}

// refWheel is a deliberately naive, tick-by-tick scheduler used only in tests.
// It keeps every pending firing in one global slice ordered by (tick, seq),
// which is exactly the "ascending tick, then registration/enqueue order"
// semantics the hierarchical wheel must reproduce without per-tick cost.
type refWheel struct {
	now     uint64
	entries map[uint64]*refEntry
	jobs    []job
	live    map[uint64]uint64 // entry id -> token of its current live job
	nextID  uint64
	nextSeq uint64
	events  []event
	pending []extOp
}

type extOp struct {
	at     uint64
	cancel bool
	// planned is the index of the targeted top-level registration, shared by
	// both runners. entry is resolved per runner from that index so the same
	// logical task is acted on regardless of numeric id allocation.
	planned int
	entry   *refEntry
}

func newRefWheel(start uint64) *refWheel {
	return &refWheel{
		now:     start,
		entries: make(map[uint64]*refEntry),
		live:    make(map[uint64]uint64),
		nextID:  1,
		nextSeq: 1,
	}
}

// schedule inserts a fresh job for e at deadline with a new monotonic token,
// mirroring insertion at a wheel bucket's tail.
func (r *refWheel) schedule(e *refEntry, deadline uint64) {
	e.deadline = deadline
	token := r.nextSeq
	r.nextSeq++
	r.live[e.id] = token
	r.jobs = append(r.jobs, job{tick: deadline, seq: token, e: e, token: token})
}

func (r *refWheel) register(deadline, period uint64, act action) uint64 {
	id := r.nextID
	r.nextID++
	e := &refEntry{id: id, deadline: deadline, period: period, action: act}
	r.entries[id] = e
	r.schedule(e, deadline)
	return id
}

// invalidate marks e's current job stale, mirroring bucket unlink. The stale
// job stays in the slice but is skipped when reached, so no in-flight ordering
// is disturbed.
func (r *refWheel) invalidate(e *refEntry) {
	delete(r.live, e.id)
}

func (r *refWheel) cancel(id uint64) {
	e, ok := r.entries[id]
	if !ok || e.dead {
		return
	}
	e.dead = true
	r.invalidate(e)
	delete(r.entries, id)
}

func (r *refWheel) reschedule(id uint64, deadline uint64) {
	e, ok := r.entries[id]
	if !ok || e.dead {
		return
	}
	// Match the wheel: a deadline in the past is overdue and fires on the
	// current tick during the next advance.
	if deadline < r.now {
		deadline = r.now
	}
	r.invalidate(e)
	r.schedule(e, deadline)
}

func (r *refWheel) applyExternal() {
	kept := r.pending[:0]
	for _, op := range r.pending {
		if op.at != r.now {
			kept = append(kept, op)
			continue
		}
		// External operations in the differential scenarios are cancel-only.
		r.cancel(op.entry.id)
	}
	r.pending = kept
}

// advance walks every tick up to target, one tick at a time. At every tick the
// due callbacks fire first and the tick's external operations are applied
// afterwards, matching the wheel runners' advance-then-apply ordering.
func (r *refWheel) advance(target uint64) {
	if target <= r.now {
		return
	}
	// Registrations made at the starting tick are immediately overdue, like
	// on the wheel where they fire inside the first Advance.
	r.processTick(r.now)
	for r.now < target {
		r.now++
		r.processTick(r.now)
		r.applyExternal()
	}
}

func (r *refWheel) processTick(tick uint64) {
	// Keep the schedule globally ordered by (tick, seq). A callback that
	// registers a same-tick job appends it with a higher seq; re-sorting below
	// places it in this tick's tail, and re-reading the length each iteration
	// makes the loop reach it exactly like a wheel bucket drain reaches entries
	// appended to its list while firing.
	r.sortJobs()

	last := 0
	for i := 0; i < len(r.jobs); i++ {
		jb := r.jobs[i]
		if jb.tick > tick {
			break
		}
		last = i + 1
		if jb.tick < tick {
			continue // stale overdue slot, dropped in the cleanup below
		}
		e := jb.e
		if e.dead || r.live[e.id] != jb.token {
			continue // cancelled or superseded by a reschedule
		}
		r.events = append(r.events, event{tick: tick, id: e.id})
		replayRefAction(r, e)
		// The callback may have appended jobs; restore ordering so any same-tick
		// child sits at the tail and the break condition stays correct.
		r.sortJobs()
	}

	// Periodic rearm for entries still live on this tick after callbacks. A
	// self-reschedule already moved the entry (its live token changed), so the
	// token check skips it here.
	for i := 0; i < last && i < len(r.jobs); i++ {
		jb := r.jobs[i]
		if jb.tick != tick {
			continue
		}
		e := jb.e
		if e.dead || r.live[e.id] != jb.token || e.period == 0 {
			continue
		}
		r.schedule(e, tick+e.period)
	}

	// Drop all consumed jobs at or before this tick (live or stale).
	kept := r.jobs[:0]
	for _, jb := range r.jobs {
		if jb.tick > tick {
			kept = append(kept, jb)
		}
	}
	r.jobs = kept
}

func (r *refWheel) sortJobs() {
	sort.SliceStable(r.jobs, func(i, j int) bool {
		if r.jobs[i].tick != r.jobs[j].tick {
			return r.jobs[i].tick < r.jobs[j].tick
		}
		return r.jobs[i].seq < r.jobs[j].seq
	})
}

func replayRefAction(r *refWheel, e *refEntry) {
	switch e.action.kind {
	case actCancelSelf:
		r.cancel(e.id)
	case actReschedule:
		r.reschedule(e.id, r.now+uint64(e.action.relTick))
	case actSpawn:
		var child action
		if e.action.spawnAct != nil {
			child = *e.action.spawnAct
		}
		r.register(r.now+uint64(e.action.relTick), e.action.spawnPer, child)
	}
}

// ---- shared random scenario ----

type plannedReg struct {
	deadline uint64
	period   uint64
	act      action
}

type scenario struct {
	seed    int64
	horizon uint64
	regs    []plannedReg
	extOps  []extOp
}

func randomAction(rng *rand.Rand, depth int) action {
	switch rng.Intn(5) {
	case 0:
		return action{kind: actCancelSelf}
	case 1:
		child := action{kind: actNone}
		var per uint64
		if depth > 0 && rng.Intn(2) == 0 {
			child = randomAction(rng, depth-1)
			if rng.Intn(3) == 0 {
				per = uint64(1 + rng.Intn(10))
			}
		}
		childCopy := child
		return action{kind: actSpawn, relTick: rng.Intn(4), spawnPer: per, spawnAct: &childCopy}
	case 2:
		return action{kind: actReschedule, relTick: 1 + rng.Intn(6)}
	default:
		return action{kind: actNone}
	}
}

func buildScenario(rng *rand.Rand) scenario {
	horizon := uint64(120 + rng.Intn(240))
	sc := scenario{seed: rng.Int63(), horizon: horizon}
	n := 12 + rng.Intn(20)
	for i := 0; i < n; i++ {
		dl := uint64(rng.Intn(int(horizon) + 40))
		var period uint64
		if rng.Intn(3) == 0 {
			period = uint64(1 + rng.Intn(25))
		}
		sc.regs = append(sc.regs, plannedReg{deadline: dl, period: period, act: randomAction(rng, 2)})
	}
	// External operations are cancel-only: cancelling merely removes an entry
	// and so cannot introduce cross-bucket same-tick reordering, which keeps
	// the naive global-schedule reference faithful without reimplementing the
	// wheel's bucket-level heap tie-breaking. Reschedule ordering is covered by
	// the deterministic scenario tests instead.
	m := rng.Intn(6)
	for i := 0; i < m; i++ {
		sc.extOps = append(sc.extOps, extOp{
			at:      uint64(1 + rng.Intn(int(horizon))),
			cancel:  true,
			planned: rng.Intn(n), // top-level registration index
		})
	}
	sort.Slice(sc.extOps, func(i, j int) bool { return sc.extOps[i].at < sc.extOps[j].at })
	return sc
}

func runRefScenario(sc scenario) []event {
	r := newRefWheel(0)
	// topEntries keeps one stable entry per initial (top-level) registration,
	// addressed by the same planned index the wheel harness uses for handles.
	// External operations therefore target identical logical tasks in both
	// runners without relying on numeric id allocation interleaved with spawns.
	topEntries := make([]*refEntry, len(sc.regs))
	for i, pr := range sc.regs {
		id := r.register(pr.deadline, pr.period, pr.act)
		topEntries[i] = r.entries[id]
	}
	for _, op := range sc.extOps {
		r.pending = append(r.pending, extOp{
			at: op.at, cancel: op.cancel, entry: topEntries[op.planned],
		})
	}
	r.advance(sc.horizon)
	return r.events
}

// wheelHarness drives a real Wheel and the externally queued operations that
// the reference runs between ticks, keeping all test-only state outside the
// production type.
type wheelHarness struct {
	w       *Wheel
	events  []event
	ext     map[uint64][]extOp
	handles []Handle
}

func newWheelHarness() *wheelHarness {
	return &wheelHarness{w: New(0), ext: map[uint64][]extOp{}}
}

func (h *wheelHarness) register(sc scenario, i int) Handle {
	pr := sc.regs[i]
	var hdl Handle
	hdl = h.w.Register(pr.deadline, pr.period, func(now uint64) {
		h.events = append(h.events, event{tick: now, id: hdl.id})
		h.replay(hdl, pr.act, now)
	})
	return hdl
}

func (h *wheelHarness) replay(self Handle, act action, now uint64) {
	switch act.kind {
	case actCancelSelf:
		_ = self.Cancel()
	case actReschedule:
		_ = self.Reschedule(now + uint64(act.relTick))
	case actSpawn:
		var child action
		if act.spawnAct != nil {
			child = *act.spawnAct
		}
		per := act.spawnPer
		var ch Handle
		ch = h.w.Register(now+uint64(act.relTick), per, func(n uint64) {
			h.events = append(h.events, event{tick: n, id: ch.id})
			h.replay(ch, child, n)
		})
	}
}

func (h *wheelHarness) applyAt(at uint64) {
	for _, op := range h.ext[at] {
		_ = h.handles[op.planned].Cancel()
	}
	delete(h.ext, at)
}

// Both runners visit the wheel at the same ordered set of "decision ticks":
// every external-operation tick and the horizon. At each decision tick the
// clock is advanced first and the tick's external operations are applied only
// afterwards, so the wheel's virtual now is identical when an op runs in both
// modes. The only remaining difference is whether the empty ticks between
// decision ticks are crossed one by one or in a single jump, which is precisely
// the step/jump equivalence under test.
func runWheelStep(sc scenario) ([]event, uint64) {
	h := newWheelHarness()
	h.handles = make([]Handle, len(sc.regs))
	for i := range sc.regs {
		h.handles[i] = h.register(sc, i)
	}
	for _, op := range sc.extOps {
		h.ext[op.at] = append(h.ext[op.at], op)
	}
	var visited uint64
	tick := uint64(0)
	for _, dt := range decisionTicks(sc) {
		for tick < dt {
			tick++
			visited += h.w.Advance(tick)
		}
		// Clock is now at dt: apply this tick's external operations afterwards.
		h.applyAt(dt)
	}
	return h.events, visited
}

func runWheelJump(sc scenario) ([]event, uint64) {
	h := newWheelHarness()
	h.handles = make([]Handle, len(sc.regs))
	for i := range sc.regs {
		h.handles[i] = h.register(sc, i)
	}
	for _, op := range sc.extOps {
		h.ext[op.at] = append(h.ext[op.at], op)
	}
	var jumpVisited uint64
	for _, dt := range decisionTicks(sc) {
		// Advance the clock to dt first, then apply this tick's external
		// operations: identical ordering to the step runner.
		jumpVisited += h.w.Advance(dt)
		h.applyAt(dt)
	}
	return h.events, jumpVisited
} // decisionTicks is the ordered union of external-op ticks and the horizon,
// clipped to [1, horizon]. Both runners synchronise the virtual clock on it.
func decisionTicks(sc scenario) []uint64 {
	seen := map[uint64]bool{}
	var ticks []uint64
	add := func(t uint64) {
		if t >= 1 && t <= sc.horizon && !seen[t] {
			seen[t] = true
			ticks = append(ticks, t)
		}
	}
	for _, op := range sc.extOps {
		add(op.at)
	}
	add(sc.horizon)
	sort.Slice(ticks, func(i, j int) bool { return ticks[i] < ticks[j] })
	return ticks
}

func eventsEqual(a, b []event) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func TestStepVsJumpEquivalence(t *testing.T) {
	// Property under test: jumping over empty ticks changes only the work done,
	// never the observable callback sequence or the set of non-empty buckets
	// visited. This is the headline requirement for the virtual clock.
	const iterations = 200
	rng := rand.New(rand.NewSource(20261204))
	for it := 0; it < iterations; it++ {
		sc := buildScenario(rng)

		stepEvents, stepVisited := runWheelStep(sc)
		jumpEvents, jumpVisited := runWheelJump(sc)

		if !eventsEqual(stepEvents, jumpEvents) {
			t.Fatalf("iter %d seed %d: jump wheel diverged from step wheel\nstep=%v\njump=%v",
				it, sc.seed, stepEvents, jumpEvents)
		}
		if stepVisited != jumpVisited {
			t.Fatalf("iter %d seed %d: visited buckets mismatch step=%d jump=%d",
				it, sc.seed, stepVisited, jumpVisited)
		}
	}
}

// TestReferenceDifferentialNoCollision drives the naive per-tick reference with
// scenarios engineered so no two independently scheduled tasks ever share an
// absolute tick (same-tick spawns are still allowed, since both runners append
// them to the tail in callback order). With no cross-bucket same-tick collision,
// the reference's global enqueue ordering is exactly the wheel's bucket-FIFO
// ordering, so the two independent implementations must agree on every event.
func TestReferenceDifferentialNoCollision(t *testing.T) {
	const iterations = 100
	rng := rand.New(rand.NewSource(77123))
	for it := 0; it < iterations; it++ {
		sc := buildCollisionFreeScenario(rng)
		refEvents := runRefScenario(sc)
		stepEvents, _ := runWheelStep(sc)
		jumpEvents, _ := runWheelJump(sc)

		if !eventsEqual(refEvents, stepEvents) {
			t.Fatalf("iter %d seed %d: step wheel diverged from reference\n ref=%v\nstep=%v",
				it, sc.seed, refEvents, stepEvents)
		}
		if !eventsEqual(refEvents, jumpEvents) {
			t.Fatalf("iter %d seed %d: jump wheel diverged from reference\n ref=%v\njump=%v",
				it, sc.seed, refEvents, jumpEvents)
		}
	}
}

// buildCollisionFreeScenario creates one-shot and periodic tasks whose initial
// deadlines are pairwise distinct; periodic periods and horizons are chosen so
// the periodic streams also stay on distinct ticks, and external operations are
// cancel-only. Same-tick children spawned from callbacks remain permitted.
func buildCollisionFreeScenario(rng *rand.Rand) scenario {
	horizon := uint64(200 + rng.Intn(200))
	sc := scenario{seed: rng.Int63(), horizon: horizon}

	used := map[uint64]bool{0: true}
	uniqueDeadline := func() uint64 {
		for {
			d := uint64(1 + rng.Intn(int(horizon)))
			if !used[d] {
				used[d] = true
				return d
			}
		}
	}

	n := 8 + rng.Intn(10)
	for i := 0; i < n; i++ {
		dl := uniqueDeadline()
		// Only one periodic task, with a period larger than the horizon, so it
		// fires exactly once inside the run and cannot collide with another
		// task's tick. All others are one-shot.
		var period uint64
		if i == 0 {
			period = horizon + 1
		}
		// Use only none/cancel-self actions here to keep spawns from landing on
		// already-occupied ticks; spawn-chain ordering is covered separately by
		// the deterministic same-tick tests.
		var act action
		if rng.Intn(4) == 0 {
			act = action{kind: actCancelSelf}
		}
		sc.regs = append(sc.regs, plannedReg{deadline: dl, period: period, act: act})
	}

	// A few cancel-only external ops on distinct ticks.
	for i := 0; i < rng.Intn(4); i++ {
		sc.extOps = append(sc.extOps, extOp{
			at:      uniqueDeadline(),
			cancel:  true,
			planned: rng.Intn(len(sc.regs)),
		})
	}
	sort.Slice(sc.extOps, func(i, j int) bool { return sc.extOps[i].at < sc.extOps[j].at })
	return sc
}
