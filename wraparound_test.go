package wsteal

import "testing"

// TestSlotRecycleSamePosition pins the case where a slot is reused at the
// same logical position by a different task.  The stale ticket still
// points at the right position of the same generation, but the task
// object it observed is gone; identity, not position, must decide.
func TestSlotRecycleSamePosition(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(10)) // pos 0, slot 0

	stale := d.BeginSteal() // lo=0 hi=1
	cand, ok := stale.ReadSlot()
	if !ok || cand.Slot != 0 || cand.Pos != 0 || cand.TaskID() != 10 {
		t.Fatalf("read = %+v,%v; want task 10 at pos 0 slot 0", cand, ok)
	}

	// The owner drains the deque; position 0 becomes free again.
	if got, ok := d.Pop(); !ok || got.ID != 10 {
		t.Fatalf("pop = %+v,%v; want task 10", got, ok)
	}
	// A new task lands in the very same logical position and slot.
	d.Push(task(11)) // pos 0, slot 0
	g, _ := d.Gen(0)
	if g.Lo != 0 || g.Hi != 1 {
		t.Fatalf("cursors lo=%d hi=%d, want 0/1", g.Lo, g.Hi)
	}
	if s := g.Slots[0]; s.Pos != 0 || s.TaskID != 11 {
		t.Fatalf("slot 0 = %+v, want task 11 at pos 0", s)
	}

	if got, out := stale.Commit(); out != OutcomeConflict {
		t.Fatalf("stale commit = %+v %s, want conflict", got, out)
	}
	if got, ok := d.Pop(); !ok || got.ID != 11 {
		t.Fatalf("pop = %+v,%v; want task 11 intact", got, ok)
	}
	if d.Stats().Conflicts != 1 {
		t.Fatalf("Conflicts = %d, want 1", d.Stats().Conflicts)
	}
}

// TestSlotRecycleAcrossWraparound reuses a slot at a different logical
// position after the ring wraps.  The stale ticket must be rejected even
// though it still finds a task in its slot.
func TestSlotRecycleAcrossWraparound(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(1)) // pos 0, slot 0
	d.Push(task(2)) // pos 1, slot 1

	stale := d.BeginSteal() // lo=0 hi=2
	cand, ok := stale.ReadSlot()
	if !ok || cand.Pos != 0 || cand.Slot != 0 || cand.TaskID() != 1 {
		t.Fatalf("read = %+v,%v; want task 1 pos 0 slot 0", cand, ok)
	}

	// A concurrent thief takes the task the stale ticket read, moving lo
	// to 1 and clearing slot 0.
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 1 {
		t.Fatalf("steal = %d %s, want task 1", got.ID, out)
	}
	// Owner pop frees position 1.
	if got, ok := d.Pop(); !ok || got.ID != 2 {
		t.Fatalf("pop = %+v,%v; want task 2", got, ok)
	}
	// Two pushes wrap slot 0 and slot 1 back into use.
	d.Push(task(3)) // pos 1, slot 1
	d.Push(task(4)) // pos 2, slot 0 (recycled, different position)
	g, _ := d.Gen(0)
	if g.Lo != 1 || g.Hi != 3 {
		t.Fatalf("cursors lo=%d hi=%d, want 1/3", g.Lo, g.Hi)
	}
	if s := g.Slots[0]; s.Pos != 2 || s.TaskID != 4 {
		t.Fatalf("slot 0 = %+v, want task 4 at pos 2", s)
	}

	if got, out := stale.Commit(); out != OutcomeConflict {
		t.Fatalf("stale commit = %+v %s, want conflict", got, out)
	}
	// Both live tasks are intact and still steal in FIFO order.
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 3 {
		t.Fatalf("steal = %d %s, want task 3", got.ID, out)
	}
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 4 {
		t.Fatalf("steal = %d %s, want task 4", got.ID, out)
	}
	if d.Len() != 0 {
		t.Fatalf("len = %d, want 0", d.Len())
	}
}

// TestWraparoundStealOrder drives several turns around a capacity-4 ring
// and checks that thief order follows logical positions, not slot
// indices.
func TestWraparoundStealOrder(t *testing.T) {
	d := New(WithCapacity(4))
	for i := 0; i < 4; i++ {
		d.Push(task(i)) // pos 0..3, slots 0..3
	}
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 0 {
		t.Fatalf("steal = %d %s, want task 0", got.ID, out)
	}
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 1 {
		t.Fatalf("steal = %d %s, want task 1", got.ID, out)
	}
	d.Push(task(4)) // pos 4, slot 0 recycled
	d.Push(task(5)) // pos 5, slot 1 recycled
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 2 {
		t.Fatalf("steal = %d %s, want task 2", got.ID, out)
	}
	d.Push(task(6)) // pos 6, slot 2 recycled
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 3 {
		t.Fatalf("steal = %d %s, want task 3", got.ID, out)
	}
	d.Push(task(7)) // pos 7, slot 3 recycled
	for want := 4; want <= 7; want++ {
		got, out := stealOnce(d)
		if out != OutcomeStolen || got.ID != want {
			t.Fatalf("steal = %d %s, want task %d", got.ID, out, want)
		}
	}
	g, _ := d.Gen(0)
	if g.Lo != 8 || g.Hi != 8 {
		t.Fatalf("cursors lo=%d hi=%d, want 8/8", g.Lo, g.Hi)
	}
	if d.Stats().Steals != 8 || d.Stats().Growths != 0 {
		t.Fatalf("stats = %+v, want 8 steals and no growth", d.Stats())
	}
}

// TestPausedStealHoldsLeaseUntilResolved pauses a steal across a push
// that grows the deque, then resumes it after the copy.  The task must
// still be returned exactly once and the old generation freed only when
// the paused ticket leaves.
func TestPausedStealHoldsLeaseUntilResolved(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(1))
	d.Push(task(2)) // full: pos 0,1

	paused := d.BeginSteal()
	if c, ok := paused.ReadSlot(); !ok || c.TaskID() != 1 {
		t.Fatalf("paused read = %+v,%v; want task 1", c, ok)
	}
	d.Push(task(3)) // grows gen 0 -> gen 1, gen 0 frozen but alive

	g0, _ := d.Gen(0)
	if !g0.Frozen || g0.Released {
		t.Fatalf("paused gen0 frozen=%v released=%v, want frozen and alive", g0.Frozen, g0.Released)
	}
	if g0.Slots == nil {
		t.Fatalf("old array released while a ticket still holds it")
	}
	if g0.Slots[0].TaskID != 1 {
		t.Fatalf("old array no longer shows task 1: %+v", g0.Slots[0])
	}
	if got, out := paused.Commit(); out != OutcomeStolen || got.ID != 1 {
		t.Fatalf("paused commit = %d %s, want task 1 stolen", got.ID, out)
	}
	if g0, _ := d.Gen(0); !g0.Released || g0.Leases != 0 {
		t.Fatalf("gen0 after commit released=%v leases=%d", g0.Released, g0.Leases)
	}
	if d.Len() != 2 {
		t.Fatalf("len = %d, want 2", d.Len())
	}
}

// TestAbortedStealReleasesLeaseWithoutClaiming checks that an abandoned
// in-flight steal frees the generation but returns no task.
func TestAbortedStealReleasesLeaseWithoutClaiming(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(1))
	d.Push(task(2))

	tk := d.BeginSteal()
	if _, ok := tk.ReadSlot(); !ok {
		t.Fatalf("read failed")
	}
	d.Push(task(3)) // grow while the ticket is in flight
	if g, _ := d.Gen(0); g.Released {
		t.Fatalf("gen0 released while ticket in flight")
	}
	tk.Abort()
	if !tk.Finished() {
		t.Fatalf("ticket not finished after abort")
	}
	if g, _ := d.Gen(0); !g.Released || g.Leases != 0 {
		t.Fatalf("gen0 after abort released=%v leases=%d", g.Released, g.Leases)
	}
	if d.Stats().Aborts != 1 || d.Stats().Steals != 0 {
		t.Fatalf("stats = %+v", d.Stats())
	}
	if d.Len() != 3 {
		t.Fatalf("len = %d, want 3", d.Len())
	}
	// Abort on an already finished ticket is a no-op.
	step := d.Step()
	tk.Abort()
	if d.Stats().Aborts != 1 || d.Step() != step {
		t.Fatalf("second abort changed state: %+v step %d->%d", d.Stats(), step, d.Step())
	}
}

// TestMultipleGrowthsReleaseOnLeaseDrain grows several generations while
// tickets keep collecting, verifying only fully drained generations are
// released and that live generations walk forward in order.
func TestMultipleGrowthsReleaseOnLeaseDrain(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(1))
	d.Push(task(2))
	a := d.BeginSteal()
	b := d.BeginSteal()
	a.ReadSlot()
	b.ReadSlot()

	d.Push(task(3)) // gen 1, capacity 4
	d.Push(task(4))
	d.Push(task(5)) // gen 1 full, grows to gen 2 (capacity 8)

	g1, _ := d.Gen(1)
	if !g1.Frozen {
		t.Fatalf("gen1 should be frozen, capacity %d size %d", g1.Capacity, g1.Size)
	}
	// No ticket ever held gen 1, so it is released the moment it is
	// replaced.
	if !g1.Released || g1.Leases != 0 || g1.Slots != nil {
		t.Fatalf("unleased gen1 = %+v, want released", g1)
	}
	if live := d.LiveGenerations(); len(live) != 2 || live[0] != 0 || live[1] != 2 {
		t.Fatalf("live = %v, want [0 2]", live)
	}
	if g0, _ := d.Gen(0); g0.Released {
		t.Fatalf("gen0 released while two tickets hold it")
	}

	if _, out := a.Commit(); out != OutcomeStolen {
		t.Fatalf("a commit = %s, want stolen", out)
	}
	if g0, _ := d.Gen(0); g0.Released || g0.Leases != 1 {
		t.Fatalf("gen0 after first commit released=%v leases=%d", g0.Released, g0.Leases)
	}
	if _, out := b.Commit(); out != OutcomeConflict {
		t.Fatalf("b commit = %s, want conflict (task 1 already claimed)", out)
	}
	if g0, _ := d.Gen(0); !g0.Released || g0.Leases != 0 {
		t.Fatalf("gen0 after all leases left released=%v leases=%d", g0.Released, g0.Leases)
	}
	if st := d.Stats(); st.Growths != 2 || st.GenerationsReleased != 2 || st.Steals != 1 {
		t.Fatalf("stats = %+v, want growths=2 released=2 steals=1", st)
	}
	if d.Len() != 4 {
		t.Fatalf("len = %d, want 4", d.Len())
	}
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 2 {
		t.Fatalf("steal = %d %s, want task 2", got.ID, out)
	}
}
