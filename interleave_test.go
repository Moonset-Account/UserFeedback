package wsteal

import "testing"

// TestLastTaskContentionsReplay pins the last-task race between the owner
// and a thief in both commit orders.  Exactly one side may win; the
// loser learns about it and may retry.
func TestLastTaskContentionsReplay(t *testing.T) {
	t.Run("thief wins then owner sees empty", func(t *testing.T) {
		d := New()
		d.Push(task(1))
		tk := d.BeginSteal()
		cand, ok := tk.ReadSlot()
		if !ok || cand.TaskID() != 1 || cand.Pos != 0 {
			t.Fatalf("read = %+v,%v; want task 1 at pos 0", cand, ok)
		}
		if _, out := tk.Commit(); out != OutcomeStolen {
			t.Fatalf("steal commit = %s, want stolen", out)
		}
		if _, ok := d.Pop(); ok {
			t.Fatalf("owner pop succeeded after thief claimed the last task")
		}
		if d.Stats().Steals != 1 || d.Stats().Pops != 0 || d.Stats().EmptyPops != 1 {
			t.Fatalf("stats = %+v", d.Stats())
		}
	})

	t.Run("owner wins then thief conflicts and retries", func(t *testing.T) {
		d := New()
		d.Push(task(1))
		tk := d.BeginSteal()
		if _, ok := tk.ReadSlot(); !ok {
			t.Fatalf("read on one-task deque failed")
		}
		owned, ok := d.Pop()
		if !ok || owned.ID != 1 {
			t.Fatalf("owner pop = %+v,%v; want task 1", owned, ok)
		}
		if got, out := tk.Commit(); out != OutcomeConflict {
			t.Fatalf("stale commit = %+v %s, want conflict", got, out)
		}
		if !tk.Finished() {
			t.Fatalf("ticket not finished after commit")
		}
		// The loser retries and now observes an empty deque.
		retry := d.BeginSteal()
		if _, out := retry.Commit(); out != OutcomeEmpty {
			t.Fatalf("retry commit = %s, want empty", out)
		}
		if d.Stats().Conflicts != 1 || d.Stats().Pops != 1 || d.Stats().EmptySteals != 1 {
			t.Fatalf("stats = %+v", d.Stats())
		}
		if d.Len() != 0 {
			t.Fatalf("len = %d after contention, want 0", d.Len())
		}
	})

	t.Run("owner pops newest and thief still takes the oldest", func(t *testing.T) {
		d := New()
		d.Push(task(1))
		d.Push(task(2))
		tk := d.BeginSteal()
		if _, ok := tk.ReadSlot(); !ok {
			t.Fatalf("read failed")
		}
		if got, ok := d.Pop(); !ok || got.ID != 2 {
			t.Fatalf("owner pop = %+v,%v; want task 2", got, ok)
		}
		// The ticket's slot still holds task 1 at its original position,
		// and the steal end has not moved, so the claim is still valid.
		got, out := tk.Commit()
		if out != OutcomeStolen || got.ID != 1 {
			t.Fatalf("commit = %d %s, want task 1 stolen", got.ID, out)
		}
		if d.Len() != 0 {
			t.Fatalf("len = %d, want 0", d.Len())
		}
		if d.Stats().Pops != 1 || d.Stats().Steals != 1 || d.Stats().Conflicts != 0 {
			t.Fatalf("stats = %+v", d.Stats())
		}
	})

	t.Run("thief stale read conflicts after the slot is reused", func(t *testing.T) {
		d := New(WithCapacity(2))
		d.Push(task(1)) // pos 0, slot 0
		d.Push(task(2)) // pos 1, slot 1
		tk := d.BeginSteal()
		if c, ok := tk.ReadSlot(); !ok || c.TaskID() != 1 {
			t.Fatalf("read = %+v,%v; want task 1", c, ok)
		}
		// Owner drains both tasks and pushes back into the freed slot.
		d.Pop()
		d.Pop()
		d.Push(task(3)) // pos 0, slot 0 again
		cand, out := tk.Commit()
		if out != OutcomeConflict {
			t.Fatalf("stale commit = %+v, want conflict", cand)
		}
		// Retry sees the actual front, task 3.
		got, out := stealOnce(d)
		if out != OutcomeStolen || got.ID != 3 {
			t.Fatalf("retry = %d %s, want task 3", got.ID, out)
		}
	})
}

// TestGrowReleasesOnlyAfterLastOldWindowLeaves pins the retirement rule:
// a generation that was grown is frozen immediately but its storage is
// released only once the last ticket that started against it has left.
func TestGrowReleasesOnlyAfterLastOldWindowLeaves(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(1))
	d.Push(task(2))

	a := d.BeginSteal() // pins generation 0
	ca, ok := a.ReadSlot()
	if !ok || ca.TaskID() != 1 {
		t.Fatalf("a read = %+v,%v; want task 1", ca, ok)
	}
	b := d.BeginSteal() // a second in-flight steal on the same generation
	cb, ok := b.ReadSlot()
	if !ok || cb.TaskID() != 1 {
		t.Fatalf("b read = %+v,%v; want task 1", cb, ok)
	}

	// This push overflows capacity 2, grows to 4, and must not free the
	// old array because both tickets still hold it.
	d.Push(task(3))
	g0, _ := d.Gen(0)
	g1, _ := d.Gen(1)
	if !g0.Frozen || g0.Released {
		t.Fatalf("gen0 frozen=%v released=%v after grow", g0.Frozen, g0.Released)
	}
	if g0.Leases != 2 || g1.Leases != 0 {
		t.Fatalf("leases gen0=%d gen1=%d, want 2/0", g0.Leases, g1.Leases)
	}
	if g1.Capacity != 4 || g1.Size != 3 || g1.Hi != 3 || g1.Lo != 0 {
		t.Fatalf("gen1 = %+v", g1)
	}
	// The surviving tasks were copied into the new array in order.
	if g1.Slots[0].TaskID != 1 || g1.Slots[1].TaskID != 2 {
		t.Fatalf("gen1 slots = %+v", g1.Slots)
	}
	if live := d.LiveGenerations(); len(live) != 2 {
		t.Fatalf("live generations = %v, want both", live)
	}

	// First ticket commits: it may still claim the task through the new
	// array, but gen0 stays alive for the second ticket.
	got, out := a.Commit()
	if out != OutcomeStolen || got.ID != 1 {
		t.Fatalf("a commit = %d %s, want task 1 stolen", got.ID, out)
	}
	if g0, _ := d.Gen(0); g0.Released || g0.Leases != 1 {
		t.Fatalf("gen0 released=%v leases=%d after first commit", g0.Released, g0.Leases)
	}
	if d.Len() != 2 || d.GenerationNo() != 1 {
		t.Fatalf("len=%d gen=%d, want 2 on gen 1", d.Len(), d.GenerationNo())
	}

	// The second ticket also read task 1, but it is now claimed: conflict.
	// Its departure releases the old array.
	if _, out := b.Commit(); out != OutcomeConflict {
		t.Fatalf("b commit = %s, want conflict", out)
	}
	if g0, _ := d.Gen(0); !g0.Released || g0.Leases != 0 || g0.Slots != nil {
		t.Fatalf("gen0 after last lease = %+v", g0)
	}
	if live := d.LiveGenerations(); len(live) != 1 || live[0] != 1 {
		t.Fatalf("live generations = %v, want [1]", live)
	}
	if rel := d.ReleasedGenerations(); len(rel) != 1 || rel[0] != 0 {
		t.Fatalf("released = %v, want [0]", rel)
	}
	// Exactly one task object was handed out for task 1.
	if d.Stats().Steals != 1 {
		t.Fatalf("Steals = %d, want 1", d.Stats().Steals)
	}
	// The remaining task 2 and the new task 3 are intact.
	if got, ok := d.Pop(); !ok || got.ID != 3 {
		t.Fatalf("pop = %+v,%v; want task 3", got, ok)
	}
	if d.Len() != 1 {
		t.Fatalf("len = %d, want 1 (task 2)", d.Len())
	}
}
