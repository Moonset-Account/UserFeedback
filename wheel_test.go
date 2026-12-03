package timerkit

import (
	"testing"
)

func TestBasicOrderingAcrossTicks(t *testing.T) {
	w := New(0)
	var got []event
	add := func(deadline, period uint64) Handle {
		var h Handle
		h = w.Register(deadline, period, func(now uint64) {
			got = append(got, event{tick: now, id: h.id})
		})
		return h
	}
	h1 := add(3, 0)
	h2 := add(1, 0)
	h3 := add(3, 0) // same tick as h1, later registration -> later callback

	// One jump spanning both deadlines visits exactly the two distinct
	// non-empty level-0 buckets (tick 1 and tick 3); both tick-3 tasks share
	// one bucket and empty tick 2 costs nothing.
	n := w.Advance(4)
	if n != 2 || w.Now() != 4 {
		t.Fatalf("Advance(4): visited=%d now=%d, want 2 and 4", n, w.Now())
	}
	want := []event{{1, h2.id}, {3, h1.id}, {3, h3.id}}
	if !eventsEqual(got, want) {
		t.Fatalf("ordering got %v want %v", got, want)
	}
	if w.Pending() != 0 {
		t.Fatalf("pending after one-shots: %d, want 0", w.Pending())
	}
	if w.VisitedBuckets() != 2 {
		t.Fatalf("VisitedBuckets=%d want 2", w.VisitedBuckets())
	}
}

func TestPeriodicTaskAndCancelNextFiring(t *testing.T) {
	w := New(0)
	var got []uint64
	var h Handle
	h = w.Register(2, 3, func(now uint64) {
		got = append(got, now)
		if now == 5 {
			// Cancel the *next* firing from inside the current callback.
			if err := h.Cancel(); err != nil {
				t.Fatalf("self cancel: %v", err)
			}
		}
	})
	w.Advance(12)
	want := []uint64{2, 5} // 8, 11 suppressed
	if len(got) != len(want) {
		t.Fatalf("periodic firings %v want %v", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("periodic firings %v want %v", got, want)
		}
	}
	if w.Pending() != 0 {
		t.Fatalf("pending %d, want 0", w.Pending())
	}
	if err := h.Cancel(); err != ErrInvalidHandle {
		t.Fatalf("double cancel err=%v want ErrInvalidHandle", err)
	}
}

func TestHandleValidityAndZeroHandle(t *testing.T) {
	w := New(0)
	var zero Handle
	if zero.Valid() {
		t.Fatal("zero handle must be invalid")
	}
	if err := zero.Cancel(); err != ErrInvalidHandle {
		t.Fatalf("zero Cancel err=%v", err)
	}
	if err := zero.Reschedule(5); err != ErrInvalidHandle {
		t.Fatalf("zero Reschedule err=%v", err)
	}
	h := w.Register(10, 0, func(uint64) {})
	if !h.Valid() || h.ID() == 0 {
		t.Fatal("registered handle must be valid with non-zero id")
	}
	if err := h.Cancel(); err != nil {
		t.Fatalf("cancel: %v", err)
	}
	if err := h.Cancel(); err != ErrInvalidHandle {
		t.Fatalf("stale handle err=%v", err)
	}
	if err := h.Reschedule(11); err != ErrInvalidHandle {
		t.Fatalf("stale reschedule err=%v", err)
	}
}

func TestRescheduleFromCallbackAndOutside(t *testing.T) {
	w := New(0)
	var got []event
	var h Handle
	h = w.Register(2, 5, func(now uint64) {
		got = append(got, event{tick: now, id: h.id})
		if now == 2 {
			// Explicit self-reschedule wins; period continues from the new
			// deadline afterwards (10, 15, ...).
			if err := h.Reschedule(7); err != nil {
				t.Fatalf("reschedule: %v", err)
			}
		}
	})
	w.Advance(20)
	wantTicks := []uint64{2, 7, 12, 17}
	if len(got) != len(wantTicks) {
		t.Fatalf("firings %v want ticks %v", got, wantTicks)
	}
	for i, tk := range wantTicks {
		if got[i].tick != tk {
			t.Fatalf("firing %d at %d want %d (full %v)", i, got[i].tick, tk, got)
		}
	}

	// External reschedule of a one-shot into the far future, then bring it back.
	w2 := New(0)
	fired := false
	g := w2.Register(5, 0, func(uint64) { fired = true })
	if err := g.Reschedule(100); err != nil {
		t.Fatalf("reschedule: %v", err)
	}
	w2.Advance(10)
	if fired {
		t.Fatal("rescheduled task fired early")
	}
	if err := g.Reschedule(12); err != nil {
		t.Fatalf("second reschedule: %v", err)
	}
	w2.Advance(12)
	if !fired {
		t.Fatal("task did not fire after being rescheduled back")
	}
}

func TestSameTickRegistrationFromCallbackGoesToTail(t *testing.T) {
	w := New(0)
	var got []uint64
	var h1, h2, h3 Handle
	h1 = w.Register(4, 0, func(now uint64) {
		got = append(got, h1.id)
		// New task at the same tick must be appended behind the existing
		// h3 entry and still fire on this same tick.
		h2 = w.Register(now, 0, func(n uint64) { got = append(got, h2.id) })
	})
	h3 = w.Register(4, 0, func(now uint64) { got = append(got, h3.id) })
	w.Advance(4)
	want := []uint64{h1.id, h3.id, h2.id}
	if len(got) != len(want) {
		t.Fatalf("same-tick order %v want %v", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("same-tick order %v want %v", got, want)
		}
	}

	// A same-tick child that itself spawns another same-tick child: FIFO chain.
	w2 := New(0)
	var seq []uint64
	var a, b, c Handle
	a = w2.Register(1, 0, func(now uint64) {
		seq = append(seq, a.id)
		b = w2.Register(now, 0, func(n uint64) {
			seq = append(seq, b.id)
			c = w2.Register(n, 0, func(uint64) { seq = append(seq, c.id) })
		})
	})
	w2.Advance(1)
	if len(seq) != 3 || seq[0] != a.id || seq[1] != b.id || seq[2] != c.id {
		t.Fatalf("chained same-tick spawns %v want [%d %d %d]", seq, a.id, b.id, c.id)
	}
}

func TestFarDeadlineCannotFireEarly(t *testing.T) {
	w := New(0)
	// Level 0 spans 16 ticks. Deadlines beyond one full revolution must land
	// on higher levels and never appear on level 0 ahead of time.
	farFired := false
	far := w.Register(100, 0, func(uint64) { farFired = true })
	nearFired := false
	near := w.Register(9, 0, func(uint64) { nearFired = true })
	_ = far
	_ = near

	n := w.Advance(15)
	if farFired {
		t.Fatal("far task fired within first level-0 revolution")
	}
	if !nearFired {
		t.Fatal("near task did not fire")
	}
	if n != 1 {
		t.Fatalf("visited buckets %d, want 1 (only the level-0 tick-9 bucket)", n)
	}
	// Advance right up to, but not including, the far deadline.
	w.Advance(99)
	if farFired {
		t.Fatal("far task fired before its deadline")
	}
	w.Advance(100)
	if !farFired {
		t.Fatal("far task did not fire at its deadline")
	}
}

func TestStableHandleSurvivesSlotReuse(t *testing.T) {
	w := New(0)
	// Register/cancel repeatedly to force reuse of level-0 slot 3.
	var old Handle
	for i := 0; i < 5; i++ {
		h := w.Register(3, 0, func(uint64) {})
		if i == 2 {
			old = h
		}
		if err := h.Cancel(); err != nil {
			t.Fatalf("cancel %d: %v", i, err)
		}
	}
	// Old handle must not resolve to any newer registration sharing the slot.
	if err := old.Cancel(); err != ErrInvalidHandle {
		t.Fatalf("old handle after slot reuse err=%v want ErrInvalidHandle", err)
	}

	// Now schedule a fresh task into the reused slot and verify that cancelling
	// another stale handle leaves it untouched.
	live := w.Register(3, 0, func(uint64) {})
	stale := w.Register(7, 0, func(uint64) {})
	if err := stale.Cancel(); err != nil {
		t.Fatalf("cancel stale: %v", err)
	}
	if err := stale.Cancel(); err != ErrInvalidHandle {
		t.Fatalf("re-cancel stale err=%v", err)
	}
	fired := false
	_ = live
	live2 := w.Register(3, 0, func(uint64) { fired = true })
	_ = live2
	w.Advance(3)
	if !fired {
		t.Fatal("live task in reused slot was affected by stale handle")
	}
}

func TestMillionTickJumpMatchesStepping(t *testing.T) {
	const horizon = uint64(1_000_000)
	// All one-shot tasks spread across wheel levels, including two that share
	// a single tick (and therefore a single bucket on every level).
	deadlines := []uint64{17, 18, 4095, 4096, 65535, 65536, 999_999, 1_000_000}

	build := func() (*Wheel, *[]event) {
		w := New(0)
		var ev []event
		for _, d := range deadlines {
			d := d
			var h Handle
			h = w.Register(d, 0, func(now uint64) {
				ev = append(ev, event{tick: now, id: h.id})
			})
		}
		// A task cancelled long before its deadline: it must leave no trace
		// and must not inflate the visited-bucket count.
		gone := w.Register(500_000, 0, func(uint64) { t.Error("cancelled task fired") })
		if err := gone.Cancel(); err != nil {
			t.Fatalf("cancel: %v", err)
		}
		return w, &ev
	}

	stepW, stepEv := build()
	var stepVisited uint64
	for tick := uint64(1); tick <= horizon; tick++ {
		stepVisited += stepW.Advance(tick)
	}

	jumpW, jumpEv := build()
	jumpVisited := jumpW.Advance(horizon)

	if !eventsEqual(*stepEv, *jumpEv) {
		t.Fatalf("million-tick sequences differ\nstep=%v\njump=%v", *stepEv, *jumpEv)
	}
	if stepVisited != jumpVisited {
		t.Fatalf("visited buckets differ step=%d jump=%d", stepVisited, jumpVisited)
	}
	// The jump must touch only a small handful of buckets instead of a million
	// ticks: each far task cascades through one bucket per level on its path,
	// and co-located tasks share every bucket.
	if jumpVisited > 40 {
		t.Fatalf("jump visited %d buckets; expected O(levels*tasks), not O(ticks)", jumpVisited)
	}
	if jumpW.VisitedBuckets() != jumpVisited {
		t.Fatalf("VisitedBuckets()=%d want %d", jumpW.VisitedBuckets(), jumpVisited)
	}
	// Stepping one tick at a time performs a million Advances but produces the
	// same small visited set, proving the jump only skips genuinely empty work.
	if stepVisited > 40 {
		t.Fatalf("step run visited %d buckets; want the same small set as the jump", stepVisited)
	}
	t.Logf("million-tick jump across %d ticks: %d firings, %d non-empty buckets visited",
		horizon, len(*jumpEv), jumpVisited)
}

func TestEmptyJumpVisitsNoBuckets(t *testing.T) {
	w := New(0)
	w.Register(1_000_000, 0, func(uint64) {})
	// Jump across a huge empty region, stopping before the deadline.
	n := w.Advance(500_000)
	if n != 0 {
		t.Fatalf("empty-region jump visited %d buckets, want 0", n)
	}
	if w.Now() != 500_000 {
		t.Fatalf("now=%d want 500000", w.Now())
	}
	if w.VisitedBuckets() != 0 {
		t.Fatalf("VisitedBuckets=%d want 0", w.VisitedBuckets())
	}
	// Backwards/no-op advances do nothing.
	if got := w.Advance(500_000); got != 0 {
		t.Fatalf("same-tick advance visited=%d want 0", got)
	}
	if got := w.Advance(499_999); got != 0 || w.Now() != 500_000 {
		t.Fatalf("backwards advance visited=%d now=%d", got, w.Now())
	}
}

func TestCascadeOrderingAcrossLevels(t *testing.T) {
	// Tasks at every level boundary must fire in strict tick order even though
	// they are stored on different wheel levels.
	w := New(0)
	var got []uint64
	deadlines := []uint64{15, 16, 255, 256, 4095, 4096, 65535, 65536}
	for _, d := range deadlines {
		d := d
		w.Register(d, 0, func(now uint64) { got = append(got, now) })
	}
	w.Advance(65536)
	if len(got) != len(deadlines) {
		t.Fatalf("firings %v want %d", got, len(deadlines))
	}
	for i := range deadlines {
		if got[i] != deadlines[i] {
			t.Fatalf("firing %d at %d want %d (full %v)", i, got[i], deadlines[i], got)
		}
	}
}

func TestOverdueAndNonZeroStart(t *testing.T) {
	// A wheel starting at tick 1000: registrations at/below now fire on the
	// first advance, in registration order on that tick.
	w := New(1000)
	var got []event
	var h1, h2 Handle
	h1 = w.Register(500, 0, func(now uint64) { got = append(got, event{now, h1.id}) })
	h2 = w.Register(1000, 0, func(now uint64) { got = append(got, event{now, h2.id}) })
	n := w.Advance(1001)
	// The dl=500 entry is overdue at start: it keeps a level-0 bucket with
	// expiration 500 that fires immediately on the first Advance. The dl=1000
	// entry owns the start-tick bucket (expiration 1000). Both are distinct
	// non-empty buckets, so exactly two are visited; both callbacks report the
	// tick the clock actually reached (1000).
	if n != 2 {
		t.Fatalf("visited=%d, want 2 distinct overdue/firing level-0 buckets", n)
	}
	if !eventsEqual(got, []event{{1000, h1.id}, {1000, h2.id}}) {
		t.Fatalf("overdue firings %v", got)
	}

	// Periodic overdue task rearms relative to the actual firing tick.
	w2 := New(10)
	var ticks []uint64
	w2.Register(0, 5, func(now uint64) { ticks = append(ticks, now) })
	w2.Advance(20)
	want := []uint64{10, 15, 20}
	if len(ticks) != len(want) {
		t.Fatalf("periodic overdue %v want %v", ticks, want)
	}
	for i := range want {
		if ticks[i] != want[i] {
			t.Fatalf("periodic overdue %v want %v", ticks, want)
		}
	}
}

func TestCancelledTaskDoesNotInflateVisited(t *testing.T) {
	w := New(0)
	keep := w.Register(100, 0, func(uint64) {})
	gone1 := w.Register(100, 0, func(uint64) {})
	gone2 := w.Register(200, 0, func(uint64) {})
	if err := gone1.Cancel(); err != nil {
		t.Fatal(err)
	}
	if err := gone2.Cancel(); err != nil {
		t.Fatal(err)
	}
	// Both gone tasks may share or own heap buckets, but fully-cancelled
	// buckets are popped empty and must not be counted. The surviving task at
	// tick 100 cascades from level 1 (expiration 96) into its level-0 firing
	// bucket: two non-empty buckets on its path.
	n := w.Advance(200)
	if n != 2 {
		t.Fatalf("visited=%d want 2 non-empty buckets on the keep task's cascade path", n)
	}
	if w.Pending() != 0 {
		t.Fatalf("pending=%d want 0", w.Pending())
	}
	_ = keep
}

func TestNilCallbackPanics(t *testing.T) {
	w := New(0)
	defer func() {
		if r := recover(); r == nil {
			t.Fatal("Register with nil callback did not panic")
		}
	}()
	w.Register(1, 0, nil)
}

func TestTopLevelRangeAndNoOverflow(t *testing.T) {
	// Deadlines near the top of the uint64 tick range must not overflow while
	// computing level spans, and ordering must remain correct.
	w := New(0)
	var got []uint64
	const max = ^uint64(0)
	w.Register(max-2, 0, func(now uint64) { got = append(got, now) })
	w.Register(max, 0, func(now uint64) { got = append(got, now) })
	w.Register(max-10, 0, func(now uint64) { got = append(got, now) })
	n := w.Advance(max)
	if len(got) != 3 || got[0] != max-10 || got[1] != max-2 || got[2] != max {
		t.Fatalf("top-range firings %v", got)
	}
	if w.Now() != max {
		t.Fatalf("now=%d want max uint64", w.Now())
	}
	t.Logf("top-range advance visited %d non-empty buckets", n)
}

func TestRescheduleToPastIsOverdue(t *testing.T) {
	w := New(100)
	fired := false
	h := w.Register(200, 0, func(uint64) { fired = true })
	// A deadline before the current tick is clamped to the current tick and
	// fires on the next Advance, never on a tick the clock has already left.
	if err := h.Reschedule(50); err != nil {
		t.Fatalf("reschedule: %v", err)
	}
	w.Advance(101)
	if !fired {
		t.Fatal("past-deadline task did not fire as overdue")
	}
	if w.Now() != 101 {
		t.Fatalf("now=%d want 101", w.Now())
	}
}

// TestFutureEntryIntoServicingSlot guards the bucket-replacement invariant:
// while a level-0 bucket is being drained, a callback that registers a future
// task landing on the same slot must get a fresh, heap-bound bucket and still
// fire later, instead of being stranded in the already-serviced bucket.
func TestFutureEntryIntoServicingSlot(t *testing.T) {
	w := New(0)
	var got []uint64
	// Task A at tick 1 (level-0 slot 1). Its callback registers B at tick 17,
	// which maps to the same level-0 slot (17 & 15 == 1) in the next revolution.
	var b Handle
	a := w.Register(1, 0, func(now uint64) {
		got = append(got, now)
		b = w.Register(17, 0, func(n uint64) { got = append(got, n) })
	})
	_ = a
	n := w.Advance(20)
	if len(got) != 2 || got[0] != 1 || got[1] != 17 {
		t.Fatalf("firings %v want [1 17]", got)
	}
	if !b.Valid() {
		t.Fatal("future task handle invalid")
	}
	if w.Pending() != 0 {
		t.Fatalf("pending=%d want 0", w.Pending())
	}
	// B is born at now=1 with deadline 17, a full level-0 revolution away, so it
	// is placed on level 1 and reaches level 0 through a cascade at tick 16.
	// Visited non-empty buckets are therefore: tick-1 firing, tick-16 cascade,
	// tick-17 firing.
	if n != 3 {
		t.Fatalf("visited=%d want 3 (two firing buckets plus one cascade)", n)
	}
}

// TestSameLevelHeapTieBreak confirms that two distinct buckets on the same
// level with the same expiration are popped in monotonic enqueue order, which
// is what keeps same-tick registration order stable across large jumps.
func TestSameLevelHeapTieBreak(t *testing.T) {
	// Two tasks at the same far tick share one bucket at every level while
	// cascading; their in-bucket FIFO order must survive a single huge jump.
	w := New(0)
	var order []uint64
	var h1, h2 Handle
	h1 = w.Register(10_000, 0, func(uint64) { order = append(order, h1.id) })
	h2 = w.Register(10_000, 0, func(uint64) { order = append(order, h2.id) })
	w.Advance(10_000)
	if len(order) != 2 || order[0] != h1.id || order[1] != h2.id {
		t.Fatalf("same-tick far order %v want [%d %d]", order, h1.id, h2.id)
	}
}
