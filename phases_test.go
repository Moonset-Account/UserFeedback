package wsteal

import (
	"reflect"
	"testing"
)

// TestStealOrderIsFIFOAcrossGrowthAndWraparound pushes past the original
// capacity (forcing a growth), steals a couple of the oldest tasks, then
// pushes again so the ring wraps while copying, and finally drains from
// the steal end asserting strict FIFO order.
func TestStealOrderIsFIFOAcrossGrowthAndWraparound(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(1))
	d.Push(task(2))
	d.Push(task(3)) // grows gen 0 -> gen 1 (capacity 4)
	d.Push(task(4))
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 1 {
		t.Fatalf("steal = %d %s, want task 1", got.ID, out)
	}
	d.Push(task(5)) // wraps into a slot the grown array is still using
	d.Push(task(6)) // grows gen 1 -> gen 2, copying tasks 2,3,4,5
	g1, _ := d.Gen(1)
	if !g1.Frozen || !g1.Released || g1.Leases != 0 {
		t.Fatalf("gen1 frozen=%v released=%v leases=%d, want frozen/released/0",
			g1.Frozen, g1.Released, g1.Leases)
	}
	got := drainSteal(d)
	want := []int{2, 3, 4, 5, 6}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("steal order = %v, want %v", got, want)
	}
	if d.Len() != 0 {
		t.Fatalf("len = %d after drain", d.Len())
	}
}

// TestOldGenerationCandidateRemovedBeforeCommit covers a ticket that read
// its slot on the old array, lost the task to another thief, and then
// observed a growth.  Commit must conflict against the new generation
// rather than return the task a second time.
func TestOldGenerationCandidateRemovedBeforeCommit(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(1))
	d.Push(task(2))

	paused := d.BeginSteal()
	first, ok := paused.ReadSlot()
	if !ok || first.TaskID() != 1 {
		t.Fatalf("read = %+v,%v", first, ok)
	}
	// A second thief claims task 1 before the paused ticket commits.
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 1 {
		t.Fatalf("steal = %d %s", got.ID, out)
	}
	// Growth while the paused ticket still holds the old array.
	d.Push(task(3)) // gen 0 holds task 2 -> gen 1 (cap 4) holds tasks 2,3
	d.Push(task(4))
	g0, _ := d.Gen(0)
	if g0.Released {
		t.Fatalf("gen0 released while paused ticket holds it")
	}
	if got, out := paused.Commit(); out != OutcomeConflict {
		t.Fatalf("paused commit = %+v %s, want conflict", got, out)
	}
	if g0, _ := d.Gen(0); !g0.Released {
		t.Fatalf("gen0 not released after the last lease left")
	}
	if st := d.Stats(); st.Steals != 1 || st.Conflicts != 1 {
		t.Fatalf("stats = %+v", st)
	}
	// Tasks 2, 3 and 4 survive, all exactly once and in FIFO order.
	if d.Len() != 3 {
		t.Fatalf("len = %d, want 3", d.Len())
	}
	want := []int{2, 3, 4}
	if got := drainSteal(d); !reflect.DeepEqual(got, want) {
		t.Fatalf("steal order = %v, want %v", got, want)
	}
}

// TestEventsRecordEveryPhase pins the fields of a full replay: each
// phase writes one event, growth records the source generation, and the
// release event is stamped with the step of the operation that drained
// the last lease.
func TestEventsRecordEveryPhase(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(1)) // step 1, pos 0, slot 0
	d.Push(task(2)) // step 2, pos 1, slot 1

	tk := d.BeginSteal() // step 3, lo 0, hi 2
	if tk.LoRead() != 0 || tk.HiRead() != 2 {
		t.Fatalf("ticket lo=%d hi=%d", tk.LoRead(), tk.HiRead())
	}
	if c, ok := tk.ReadSlot(); !ok || c.Gen != 0 || c.Pos != 0 || c.Slot != 0 { // step 4
		t.Fatalf("read = %+v,%v", c, ok)
	}
	d.Push(task(3))                                                   // step 5: grows 0 -> 1
	if got, out := tk.Commit(); out != OutcomeStolen || got.ID != 1 { // step 6, releases gen0
		t.Fatalf("commit = %d %s", got.ID, out)
	}
	d.Pop() // step 7, task 3
	d.Pop() // step 8, task 2

	ev := d.History()
	// Growth and the push that triggered it share one step but emit two
	// events (grow then push); the commit likewise emits commit then
	// release.
	if len(ev) != 10 {
		t.Fatalf("events = %d, want 10", len(ev))
	}
	if ev[0].Kind != EventPush || ev[0].Gen != 0 || ev[0].Pos != 0 || ev[0].Slot != 0 || ev[0].TaskID != 1 {
		t.Fatalf("push event = %s", ev[0])
	}
	if ev[2].Kind != EventStealBegin || ev[2].Pos != 0 || ev[2].Slot != 0 {
		t.Fatalf("begin event = %s", ev[2])
	}
	if ev[3].Kind != EventStealRead || ev[3].TaskID != 1 || ev[3].Slot != 0 {
		t.Fatalf("read event = %s", ev[3])
	}
	if ev[4].Kind != EventGrow || ev[4].Gen != 1 || ev[4].PrevGen != 0 || ev[4].Pos != 2 {
		t.Fatalf("grow event = %s, want gen 1 prev 0 pos 2", ev[4])
	}
	if ev[5].Kind != EventPush || ev[5].Gen != 1 || ev[5].Pos != 2 || ev[5].Slot != 2 {
		t.Fatalf("push-after-grow event = %s", ev[5])
	}
	if ev[6].Kind != EventStealCommit || ev[6].Outcome != OutcomeStolen || ev[6].Gen != 0 {
		t.Fatalf("commit event = %s", ev[6])
	}
	if ev[7].Kind != EventRelease || ev[7].Gen != 0 || ev[7].Step != 6 {
		t.Fatalf("release event = %s, want gen0 at step 6", ev[7])
	}
	if ev[8].Kind != EventPop || ev[8].TaskID != 3 || ev[8].Pos != 2 {
		t.Fatalf("pop event = %s", ev[8])
	}
	if ev[9].Kind != EventPop || ev[9].TaskID != 2 || ev[9].Pos != 1 {
		t.Fatalf("pop event = %s", ev[9])
	}
	if d.Step() != 8 {
		t.Fatalf("step = %d, want 8", d.Step())
	}
}

// TestPeakStats covers the peak gauges: leases are counted per generation
// and live generations overlap only while tickets hold a retired array.
func TestPeakStats(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(1))
	d.Push(task(2))

	a := d.BeginSteal()
	b := d.BeginSteal()
	c := d.BeginSteal()
	a.ReadSlot()
	b.ReadSlot()
	c.ReadSlot()
	if got := d.Stats().PeakLeases; got != 3 {
		t.Fatalf("PeakLeases = %d, want 3", got)
	}
	d.Push(task(3)) // gen0 frozen with 3 leases, gen1 live
	if got := d.Stats().PeakLiveGenerations; got != 2 {
		t.Fatalf("PeakLiveGenerations = %d, want 2", got)
	}
	if live := d.LiveGenerations(); len(live) != 2 {
		t.Fatalf("live = %v, want two generations", live)
	}
	a.Commit() // stolen (task 1)
	c.Abort()
	if d.Stats().PeakLiveGenerations != 2 {
		t.Fatalf("peak shrank: %+v", d.Stats())
	}
	if g0, _ := d.Gen(0); g0.Leases != 1 || g0.Released {
		t.Fatalf("gen0 leases=%d released=%v, want 1/false", g0.Leases, g0.Released)
	}
	b.Commit() // conflict, but the last lease leaves and frees gen0
	if g0, _ := d.Gen(0); !g0.Released {
		t.Fatalf("gen0 not released")
	}
}

// TestCandidateAccessors covers the read-only helpers on Candidate.
func TestCandidateAccessors(t *testing.T) {
	d := New()
	d.Push(task(5))
	tk := d.BeginSteal()
	c, ok := tk.ReadSlot()
	if !ok {
		t.Fatalf("read failed")
	}
	if !c.HasTask() || c.TaskID() != 5 {
		t.Fatalf("candidate = %+v", c)
	}
	got, ok := c.Task()
	if !ok || got.ID != 5 || got.Value != "v" || got.Claimed() {
		t.Fatalf("candidate task = %+v,%v", got, ok)
	}
	empty := Candidate{Gen: 0, Pos: -1, Slot: -1}
	if empty.HasTask() || empty.TaskID() != -1 {
		t.Fatalf("empty candidate = %+v", empty)
	}
	if _, ok := empty.Task(); ok {
		t.Fatalf("empty candidate Task() = true")
	}
	if !reflect.DeepEqual(d.LiveGenerations(), []int{0}) {
		t.Fatalf("live = %v", d.LiveGenerations())
	}
}
