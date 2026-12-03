package wsteal

import "testing"

// trace builds a compact, human-readable dump of the event log so a
// failing test points at the exact replayed interleaving.
func trace(d *Deque) []string {
	ev := d.History()
	out := make([]string, len(ev))
	for i, e := range ev {
		out[i] = e.String()
	}
	return out
}

func requireEvents(t *testing.T, d *Deque, want []EventKind) {
	t.Helper()
	got := d.History()
	if len(got) != len(want) {
		t.Fatalf("event count = %d, want %d\n%s\n%s", len(got), len(want), join(trace(d)), wantKinds(want))
	}
	for i := range want {
		if got[i].Kind != want[i] {
			t.Fatalf("event[%d] kind = %s, want %s\n%s", i, got[i].Kind, want[i], join(trace(d)))
		}
	}
}

func wantKinds(kinds []EventKind) string {
	s := ""
	for i, k := range kinds {
		if i > 0 {
			s += "\n"
		}
		s += k.String()
	}
	return s
}

func join(lines []string) string {
	s := ""
	for i, l := range lines {
		if i > 0 {
			s += "\n"
		}
		s += l
	}
	return s
}

func task(id int) Task { return Task{ID: id, Value: "v"} }

// drainOwner pops from the owner end until the deque is empty.
func drainOwner(d *Deque) []int {
	var ids []int
	for {
		t, ok := d.Pop()
		if !ok {
			return ids
		}
		ids = append(ids, t.ID)
	}
}

// drainSteal steals from the top end until the deque reports empty.
func drainSteal(d *Deque) []int {
	var ids []int
	for {
		r, out := stealOnce(d)
		switch out {
		case OutcomeStolen:
			ids = append(ids, r.ID)
		case OutcomeEmpty:
			return ids
		default:
			continue
		}
	}
}

// stealOnce performs a full begin/read/commit sequence without any
// interleaving and returns the outcome.
func stealOnce(d *Deque) (Task, Outcome) {
	tk := d.BeginSteal()
	tk.ReadSlot()
	return tk.Commit()
}

func TestStealIntoEmptyDeque(t *testing.T) {
	d := New()
	tk := d.BeginSteal()
	if tk.Pos() != -1 || tk.Slot() != -1 {
		t.Fatalf("empty ticket pos=%d slot=%d, want -1/-1", tk.Pos(), tk.Slot())
	}
	if _, ok := tk.ReadSlot(); ok {
		t.Fatalf("ReadSlot on empty ticket = true, want false")
	}
	if tk.Finished() {
		t.Fatalf("ticket finished before commit")
	}
	if _, out := tk.Commit(); out != OutcomeEmpty {
		t.Fatalf("commit = %s, want empty", out)
	}
	if d.Stats().EmptySteals != 1 {
		t.Fatalf("EmptySteals = %d, want 1", d.Stats().EmptySteals)
	}
	if got := d.LiveGenerations(); len(got) != 1 || got[0] != 0 {
		t.Fatalf("live generations = %v, want [0]", got)
	}
}

func TestOwnerLIFOAndStealFIFO(t *testing.T) {
	d := New(WithCapacity(4))
	for i := 1; i <= 3; i++ {
		d.Push(task(i))
	}
	// Owner pops the newest first.
	got, ok := d.Pop()
	if !ok || got.ID != 3 {
		t.Fatalf("pop = %+v,%v want task 3", got, ok)
	}
	// Thieves take the oldest remaining first.
	next, out := stealOnce(d)
	if out != OutcomeStolen || next.ID != 1 {
		t.Fatalf("steal = %d %s, want task 1 stolen", next.ID, out)
	}
	last, out := stealOnce(d)
	if out != OutcomeStolen || last.ID != 2 {
		t.Fatalf("steal = %d %s, want task 2 stolen", last.ID, out)
	}
	if d.Len() != 0 {
		t.Fatalf("len = %d, want 0", d.Len())
	}
	if ids := drainOwner(d); len(ids) != 0 {
		t.Fatalf("owner pop from empty = %v", ids)
	}
}
