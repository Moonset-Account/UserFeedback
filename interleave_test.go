package mailbox

import (
	"sync"
	"testing"
)

// TestInterleavedScansShareOneMailbox checks that two pausable scans in
// progress observe each other's removals. A scan that pauses keeps its cursor
// as a sequence watermark, so a message removed by the other scan before that
// scan resumes is simply absent, and examination continues at the watermark.
func TestInterleavedScansShareOneMailbox(t *testing.T) {
	m := New()
	m.AppendAll("a", "b", "c", "d")

	s1 := m.BeginScan(Exact("d", "d"))
	s2 := m.BeginScan(Exact("a", "a"))

	// s1 examines "a", "b", "c" without finding "d" and pauses at cursor 4.
	info, err := s1.Step(3)
	if err != nil || info.Reason != StepBudgetExhausted || info.Examined != 3 || info.Cursor != 4 {
		t.Fatalf("s1 info = %+v err = %v", info, err)
	}

	// s2 takes "a"; s1's cursor is already past it.
	info, err = s2.Step(1)
	if err != nil || !info.Taken || info.Message.Body != "a" {
		t.Fatalf("s2 info = %+v err = %v", info, err)
	}
	assertBodies(t, info.Remaining, "b", "c", "d")

	// s1 resumes at cursor 4 and takes "d" in one examination: the removed "a"
	// does not reintroduce work or shift the cursor.
	info, err = s1.Step(1)
	if err != nil || !info.Taken || info.Message.Body != "d" || info.Examined != 1 {
		t.Fatalf("s1 info = %+v err = %v", info, err)
	}
	assertBodies(t, info.Remaining, "b", "c")
	assertBodies(t, m.Snapshot(), "b", "c")

	// A scan that already took its message cannot be continued, even to look
	// for another message.
	if info, err = s2.Step(1); err != ErrScanClosed || info.Reason != StepClosed {
		t.Fatalf("s2 resume info = %+v err = %v", info, err)
	}
}

// TestScanCursorSkipsMessageRemovedAhead checks the opposite interleaving: the
// next message a paused scan would have examined is removed by another
// receiver first. The scan resumes at its watermark, skips the gap, and reports
// queue exhaustion once it reaches the tail.
func TestScanCursorSkipsMessageRemovedAhead(t *testing.T) {
	m := New()
	m.AppendAll("a", "b", "c")
	s := m.BeginScan(Exact("zzz", "zzz"))
	info, err := s.Step(1)
	if err != nil || info.Reason != StepBudgetExhausted || info.Cursor != 2 {
		t.Fatalf("info = %+v err = %v", info, err)
	}
	// Another receiver takes "b", exactly the message at the scan's cursor.
	if msg, _, ok := m.Receive(Exact("b", "b")); !ok || msg.Body != "b" {
		t.Fatalf("receive = %v ok=%v", msg, ok)
	}
	info, err = s.Step(1)
	if err != nil || info.Taken || info.Reason != StepQueueExhausted || info.Examined != 1 {
		t.Fatalf("info = %+v err = %v", info, err)
	}
	if info.Cursor != 4 {
		t.Fatalf("cursor = %d, want 4", info.Cursor)
	}
	assertBodies(t, info.Remaining, "a", "c")
}

// TestScanReasonsAreReproducible walks a scan step by step and asserts the
// exact reason, cursor, examined count, and remaining mailbox at each pause.
func TestScanReasonsAreReproducible(t *testing.T) {
	m := New()
	m.AppendAll("x", "skip", "want", "post")
	s := m.BeginScan(Exact("want", "want"))

	type want struct {
		reason    StepReason
		examined  int
		total     int
		cursor    uint64
		taken     bool
		remaining []string
	}
	cases := []want{
		{StepBudgetExhausted, 1, 1, 2, false, []string{"x", "skip", "want", "post"}},
		{StepBudgetExhausted, 1, 2, 3, false, []string{"x", "skip", "want", "post"}},
		{StepMatched, 1, 3, 4, true, []string{"x", "skip", "post"}},
	}
	for i, c := range cases {
		info, err := s.Step(1)
		if err != nil {
			t.Fatalf("step %d: %v", i, err)
		}
		if info.Reason != c.reason || info.Examined != c.examined ||
			info.TotalExamined != c.total || info.Cursor != c.cursor || info.Taken != c.taken {
			t.Fatalf("step %d: got %+v", i, info)
		}
		if c.taken && (info.Message.Body != "want" || info.Pattern != "want") {
			t.Fatalf("step %d: took %v via %q", i, info.Message, info.Pattern)
		}
		if got := bodies(info.Remaining); len(got) != len(c.remaining) {
			t.Fatalf("step %d: remaining %v", i, got)
		} else {
			for j := range got {
				if got[j] != c.remaining[j] {
					t.Fatalf("step %d: remaining %v", i, got)
				}
			}
		}
	}
}

// TestWaiterCancelledDuringDeliveryWindow checks the deterministic meaning of
// canceling a waiter after some appends but before the delivery pass that would
// serve it: cancellation wins, and the message remains for others.
func TestWaiterCancelledDuringDeliveryWindow(t *testing.T) {
	m := New()
	w1 := m.NewWaiter(Exact("taken", "m"))
	m.Append("m")
	if err := w1.Cancel(); err != nil {
		t.Fatal(err)
	}
	// The canceled waiter no longer participates, so the message stays.
	assertBodies(t, m.Snapshot(), "m")
	if ds := m.Deliver(); len(ds) != 0 {
		t.Fatalf("deliveries = %+v", ds)
	}
	assertBodies(t, m.Snapshot(), "m")

	w2 := m.NewWaiter(Exact("later", "m"))
	if _, _, ok := w2.Result(); ok {
		t.Fatal("unexpected result before delivery")
	}
	ds := m.Deliver()
	if len(ds) != 1 || ds[0].WaiterID != w2.ID() || ds[0].Message.Body != "m" {
		t.Fatalf("deliveries = %+v", ds)
	}
}

// TestPatternChangeDuringScanMakesSkippedMessageTakeable exercises the required
// semantic: after SetPatterns rewinds, a message previously skipped becomes
// eligible again, while messages removed in the meantime remain gone.
func TestPatternChangeDuringScanMakesSkippedMessageTakeable(t *testing.T) {
	m := New()
	m.AppendAll("s1", "s2", "s3")
	// Examine two messages with patterns that cannot hit, then stop.
	s := m.BeginScan(Exact("never", "zzz"))
	info, err := s.Step(2)
	if err != nil || info.Reason != StepBudgetExhausted || info.Cursor != 3 {
		t.Fatalf("info = %+v err = %v", info, err)
	}

	// Another receive removes "s2" before the scan resumes.
	if msg, _, ok := m.Receive(Exact("s2", "s2")); !ok || msg.Body != "s2" {
		t.Fatalf("receive = %v ok=%v", msg, ok)
	}
	// Reconfigure: the cursor rewinds over what is left ("s1" and "s3").
	if err := s.SetPatterns(Prefix("s1", "s1")); err != nil {
		t.Fatal(err)
	}
	info, err = s.Step(2)
	if err != nil || !info.Taken || info.Message.Body != "s1" {
		t.Fatalf("info = %+v err = %v", info, err)
	}
	assertBodies(t, info.Remaining, "s3")
}

// TestConcurrentAppendAndScan is a smoke test that the mailbox is internally
// consistent under concurrent appends and scans. It is meant to be run with the
// race detector as well (go test -race).
func TestConcurrentAppendAndScan(t *testing.T) {
	m := New()
	const writers, perWriter = 4, 50

	var wg sync.WaitGroup
	for w := 0; w < writers; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for i := 0; i < perWriter; i++ {
				m.Append("msg")
			}
		}()
	}

	taken := 0
	var takenMu sync.Mutex
	done := make(chan struct{})
	go func() {
		defer close(done)
		for {
			s := m.BeginScan(Contains("any", "msg"))
			info, err := s.Step(1)
			if err != nil {
				return
			}
			if info.Taken {
				takenMu.Lock()
				taken++
				takenMu.Unlock()
			}
			if info.Reason == StepQueueExhausted {
				return
			}
		}
	}()

	wg.Wait()
	<-done

	// Whatever was not taken by the scanning goroutine before it stopped is
	// still there, and the total observed count is consistent with a single
	// queue that never duplicates a message.
	remaining := m.Len()
	if got := taken + remaining; got != writers*perWriter {
		t.Fatalf("taken(%d) + remaining(%d) = %d, want %d", taken, remaining, got, writers*perWriter)
	}
	seqs := m.Snapshot()
	for i := 1; i < len(seqs); i++ {
		if seqs[i-1].Seq >= seqs[i].Seq {
			t.Fatalf("snapshot not strictly ordered at %d: %v", i, seqs)
		}
	}
}
