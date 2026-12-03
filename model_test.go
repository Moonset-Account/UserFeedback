package wsteal

import (
	"math/rand"
	"testing"
)

func TestCapacityNormalization(t *testing.T) {
	cases := []struct{ in, want int }{
		{-5, 2}, {0, 2}, {1, 2}, {2, 2}, {3, 4}, {4, 4}, {5, 8}, {7, 8}, {8, 8}, {9, 16},
	}
	for _, c := range cases {
		d := New(WithCapacity(c.in))
		if got := d.Capacity(); got != c.want {
			t.Fatalf("WithCapacity(%d).Capacity = %d, want %d", c.in, got, c.want)
		}
	}
	if got := New().Capacity(); got != 2 {
		t.Fatalf("default capacity = %d, want 2", got)
	}
}

func TestGrowthCopiesSurvivorsInOrder(t *testing.T) {
	d := New(WithCapacity(2))
	for i := 1; i <= 2; i++ {
		d.Push(task(i))
	}
	// Drop the oldest, so lo advances and the copy must handle an offset.
	if got, out := stealOnce(d); out != OutcomeStolen || got.ID != 1 {
		t.Fatalf("steal = %d %s, want task 1", got.ID, out)
	}
	d.Push(task(3)) // full at pos 1,2; next push grows
	g0, _ := d.Gen(0)
	if g0.Lo != 1 || g0.Hi != 3 {
		t.Fatalf("gen0 cursors lo=%d hi=%d, want 1/3", g0.Lo, g0.Hi)
	}
	d.Push(task(4)) // grows, copies tasks 2,3 to positions 0,1
	g1, _ := d.Gen(1)
	if g1.Lo != 0 || g1.Hi != 3 || g1.Size != 3 {
		t.Fatalf("gen1 = lo %d hi %d size %d, want 0/3/3", g1.Lo, g1.Hi, g1.Size)
	}
	wantIDs := []int{2, 3, 4}
	for i, want := range wantIDs {
		if g1.Slots[i].TaskID != want || g1.Slots[i].Pos != i {
			t.Fatalf("gen1 slot %d = %+v, want task %d at pos %d", i, g1.Slots[i], want, i)
		}
	}
	// Steal order after the copy is still FIFO.
	for _, want := range wantIDs {
		got, out := stealOnce(d)
		if out != OutcomeStolen || got.ID != want {
			t.Fatalf("steal = %d %s, want %d", got.ID, out, want)
		}
	}
}

func TestPopLIFOOverRingWraparound(t *testing.T) {
	d := New(WithCapacity(2))
	d.Push(task(1))
	d.Push(task(2))
	if got, ok := d.Pop(); !ok || got.ID != 2 {
		t.Fatalf("pop = %+v,%v; want 2", got, ok)
	}
	if got, ok := d.Pop(); !ok || got.ID != 1 {
		t.Fatalf("pop = %+v,%v; want 1", got, ok)
	}
	d.Push(task(3)) // pos 2 -> slot 0
	d.Push(task(4)) // pos 3 -> slot 1
	if got, ok := d.Pop(); !ok || got.ID != 4 {
		t.Fatalf("pop = %+v,%v; want 4", got, ok)
	}
	if gained, out := stealOnce(d); out != OutcomeStolen || gained.ID != 3 {
		t.Fatalf("steal = %d %s, want 3", gained.ID, out)
	}
}

// TestTicketsReportReadState covers the phase bookkeeping exposed on the
// ticket: a commit before the slot read must not claim anything.
func TestTicketsReportReadState(t *testing.T) {
	d := New()
	d.Push(task(1))
	tk := d.BeginSteal()
	if tk.Read() || tk.Finished() {
		t.Fatalf("fresh ticket read=%v finished=%v", tk.Read(), tk.Finished())
	}
	if tk.GenNo() != 0 || tk.LoRead() != 0 || tk.HiRead() != 1 || tk.Pos() != 0 || tk.Slot() != 0 {
		t.Fatalf("ticket geometry gen=%d lo=%d hi=%d pos=%d slot=%d",
			tk.GenNo(), tk.LoRead(), tk.HiRead(), tk.Pos(), tk.Slot())
	}
	if _, out := tk.Commit(); out != OutcomeNotReady {
		t.Fatalf("commit before read = %s, want not-ready", out)
	}
	if tk.Finished() {
		t.Fatalf("not-ready commit finished the ticket early")
	}
	if _, ok := tk.ReadSlot(); !ok {
		t.Fatalf("read after not-ready commit failed")
	}
	if tk.Read() != true {
		t.Fatalf("ticket Read() = false after read")
	}
	if got, out := tk.Commit(); out != OutcomeStolen || got.ID != 1 {
		t.Fatalf("commit = %d %s, want task 1", got.ID, out)
	}
	if !tk.Finished() {
		t.Fatalf("ticket not finished after commit")
	}
	if _, ok := tk.ReadSlot(); ok {
		t.Fatalf("ReadSlot on finished ticket = true")
	}
	if _, out := tk.Commit(); out != OutcomeRetired {
		t.Fatalf("second commit = %s, want retired", out)
	}
}

func TestHistoryIsDeterministicAndOrdered(t *testing.T) {
	build := func() *Deque {
		d := New(WithCapacity(2))
		d.Push(task(1))
		d.Push(task(2))
		tk := d.BeginSteal()
		tk.ReadSlot()
		d.Push(task(3)) // grow
		tk.Commit()
		d.Pop()
		d.Pop()
		return d
	}
	one, two := build(), build()
	h1, h2 := one.History(), two.History()
	if len(h1) != len(h2) {
		t.Fatalf("history lengths differ: %d vs %d", len(h1), len(h2))
	}
	for i := range h1 {
		if h1[i] != h2[i] {
			t.Fatalf("history[%d] differs:\n%s\n%s", i, h1[i], h2[i])
		}
		if i > 0 && h1[i].Step < h1[i-1].Step {
			t.Fatalf("history[%d] step = %d goes backwards from %d", i, h1[i].Step, h1[i-1].Step)
		}
	}
	want := []EventKind{
		EventPush, EventPush, EventStealBegin, EventStealRead,
		EventGrow, EventPush, EventStealCommit, EventRelease,
		EventPop, EventPop,
	}
	requireEvents(t, one, want)
}

// TestConservationUnderRandomInterleaving drives pushes, pops, steals
// that are paused at arbitrary phases, growths and retries.  Every task
// handed out must be returned exactly once and every generation's
// storage must be released once its last ticket has left.
func TestConservationUnderRandomInterleaving(t *testing.T) {
	for seed := int64(0); seed < 60; seed++ {
		rng := rand.New(rand.NewSource(seed))
		d := New(WithCapacity(2))

		nextID := 0
		issued := map[int]bool{}
		returned := map[int]int{}
		var inFlight []Ticket

		for step := 0; step < 400; step++ {
			switch rng.Intn(10) {
			case 0, 1, 2: // owner push
				nextID++
				issued[nextID] = true
				d.Push(task(nextID))
			case 3, 4: // owner pop
				if got, ok := d.Pop(); ok {
					returned[got.ID]++
					if !issued[got.ID] {
						t.Fatalf("seed %d: popped unissued task %d", seed, got.ID)
					}
				}
			case 5, 6: // begin a steal, maybe leaves it paused
				tk := d.BeginSteal()
				if rng.Intn(2) == 0 {
					tk.ReadSlot() // paused before commit
				}
				inFlight = append(inFlight, tk)
			case 7: // resume a random in-flight steal at some phase
				if len(inFlight) == 0 {
					break
				}
				i := rng.Intn(len(inFlight))
				tk := inFlight[i]
				inFlight = append(inFlight[:i], inFlight[i+1:]...)
				if rng.Intn(4) == 0 {
					tk.Abort()
					continue
				}
				if !tk.Read() {
					tk.ReadSlot()
				}
				if got, out := tk.Commit(); out == OutcomeStolen {
					returned[got.ID]++
					if !issued[got.ID] {
						t.Fatalf("seed %d: stole unissued task %d", seed, got.ID)
					}
				} else if out == OutcomeConflict && rng.Intn(2) == 0 {
					// Loser retries later.
					inFlight = append(inFlight, d.BeginSteal())
				}
			case 8: // drain some through immediate steals
				for k := 0; k < rng.Intn(3); k++ {
					got, out := stealOnce(d)
					if out != OutcomeStolen {
						break
					}
					returned[got.ID]++
				}
			case 9: // rewind/retry check: steal from the front if any
				if d.Len() > 0 {
					got, out := stealOnce(d)
					if out != OutcomeStolen {
						t.Fatalf("seed %d: steal on non-empty deque = %s", seed, out)
					}
					returned[got.ID]++
				}
			}

			// Invariants that must hold after every replayed step.
			if d.Len() < 0 || d.Len() > d.Capacity() {
				t.Fatalf("seed %d step %d: len %d out of range for capacity %d", seed, step, d.Len(), d.Capacity())
			}
			// A released generation must never still hold a lease, and
			// every non-current live generation is a frozen predecessor
			// whose storage is pinned by at least one in-flight ticket.
			for _, no := range d.ReleasedGenerations() {
				g, _ := d.Gen(no)
				if g.Leases != 0 {
					t.Fatalf("seed %d step %d: released gen %d holds %d leases", seed, step, no, g.Leases)
				}
			}
			// Every in-flight ticket holds exactly one lease, so the
			// aggregate lease count must track the paused tickets.  Any
			// older live generation is a frozen predecessor pinned by a
			// paused ticket.
			leases := 0
			for _, no := range d.LiveGenerations() {
				g, _ := d.Gen(no)
				leases += g.Leases
				if no != d.GenerationNo() {
					if !g.Frozen {
						t.Fatalf("seed %d step %d: stale live gen %d not frozen", seed, step, no)
					}
					if g.Leases == 0 {
						t.Fatalf("seed %d step %d: stale live gen %d has no lease", seed, step, no)
					}
				}
			}
			if leases != len(inFlight) {
				t.Fatalf("seed %d step %d: total leases %d, in-flight tickets %d", seed, step, leases, len(inFlight))
			}
		}

		// Finish all in-flight tickets.
		for _, tk := range inFlight {
			if !tk.Read() {
				tk.ReadSlot()
			}
			if got, out := tk.Commit(); out == OutcomeStolen {
				returned[got.ID]++
			}
		}

		// Drain whatever remains.
		for {
			got, ok := d.Pop()
			if !ok {
				break
			}
			returned[got.ID]++
		}

		if d.Len() != 0 {
			t.Fatalf("seed %d: left %d tasks", seed, d.Len())
		}
		for id := 1; id <= nextID; id++ {
			if !issued[id] {
				continue
			}
			if returned[id] != 1 {
				t.Fatalf("seed %d: task %d returned %d times, want exactly 1", seed, id, returned[id])
			}
		}
		for _, no := range d.LiveGenerations() {
			if no != d.GenerationNo() {
				t.Fatalf("seed %d: non-current generation %d still live at end", seed, no)
			}
		}
	}
}

// TestEveryTaskReturnedAtMostOnceUnderContention has many thieves read
// the same front task before anyone commits; only one may win.
func TestEveryTaskReturnedAtMostOnceUnderContention(t *testing.T) {
	d := New(WithCapacity(4))
	d.Push(task(1))
	const thieves = 5
	tickets := make([]Ticket, thieves)
	for i := range tickets {
		tickets[i] = d.BeginSteal()
		c, ok := tickets[i].ReadSlot()
		if !ok || c.TaskID() != 1 {
			t.Fatalf("thief %d read = %+v,%v", i, c, ok)
		}
	}
	wins := 0
	for i, tk := range tickets {
		got, out := tk.Commit()
		if out == OutcomeStolen {
			wins++
			if got.ID != 1 {
				t.Fatalf("thief %d stole task %d, want 1", i, got.ID)
			}
		}
	}
	if wins != 1 {
		t.Fatalf("wins = %d, want exactly 1", wins)
	}
	if st := d.Stats(); st.Steals != 1 || st.Conflicts != thieves-1 {
		t.Fatalf("stats = %+v, want steals=1 conflicts=%d", st, thieves-1)
	}
	if d.Len() != 0 {
		t.Fatalf("len = %d, want 0", d.Len())
	}
}

func TestStringers(t *testing.T) {
	if s := task(7).String(); s != `Task(7,"v")` {
		t.Fatalf("task string = %s", s)
	}
	if s := OutcomeStolen.String(); s != "stolen" {
		t.Fatalf("outcome string = %s", s)
	}
	if s := EventGrow.String(); s != "grow" {
		t.Fatalf("event string = %s", s)
	}
	c := Candidate{Gen: 3, Pos: 9, Slot: 1}
	if s := c.String(); s != "Candidate(gen=3,pos=9,slot=1,empty)" {
		t.Fatalf("candidate string = %s", s)
	}
	e := Event{Step: 4, Kind: EventGrow, Gen: 1, PrevGen: 0, Pos: 2, Slot: -1, TaskID: -1, Outcome: OutcomeNone}
	if got, want := e.String(), "step=4 grow         gen=1 prev=0 pos=2"; got != want {
		t.Fatalf("event string = %q, want %q", got, want)
	}
	if _, ok := New().Gen(0); !ok {
		t.Fatalf("Gen(0) on fresh deque not present")
	}
	if _, ok := New().Gen(99); ok {
		t.Fatalf("Gen(99) reported present")
	}
}

func TestResetHistoryKeepsState(t *testing.T) {
	d := New()
	d.Push(task(1))
	d.ResetHistory()
	if len(d.History()) != 0 {
		t.Fatalf("history not cleared")
	}
	if d.Len() != 1 {
		t.Fatalf("len = %d, want 1", d.Len())
	}
	d.Push(task(2))
	if n := len(d.History()); n != 1 {
		t.Fatalf("history after reset = %d events, want 1", n)
	}
}
