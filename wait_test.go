package semset_test

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"testing"

	"semset"
)

func TestImmediateFailureWhenWaitIsFalse(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, map[string]int64{"a": 2})
	sess := open(t, s, "now")

	err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}})
	wantErrorIs(t, err, semset.ErrInsufficient, "no-slot take")
	if s.Pending() != 0 {
		t.Fatalf("Wait=false queued a request")
	}
	wantValue(t, s, "a", 2)
}

func TestQueueUntilReleaseThenFIFO(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, nil)
	first := open(t, s, "first")
	second := open(t, s, "second")
	held := open(t, s, "held")

	// A separate session holds both units, so both arriving requests must
	// queue behind it.
	submit(t, s, held, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 2)}})
	wantValue(t, s, "a", 2)

	firstCh := asyncSubmit(s, first, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}, Wait: true})
	waitPending(t, s, 1)
	secondCh := asyncSubmit(s, second, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}, Wait: true})
	waitPending(t, s, 2)
	pendingResult(t, firstCh, "first waiter")
	pendingResult(t, secondCh, "second waiter")

	// One unit is freed: only the earlier waiter can arrive.
	submit(t, s, held, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 1)}})
	if err := await(t, firstCh); err != nil {
		t.Fatalf("first waiter: %v", err)
	}
	pendingResult(t, secondCh, "second waiter after first admitted")
	if s.Pending() != 1 {
		t.Fatalf("pending = %d, want 1", s.Pending())
	}
	if got := first.Ledger()["a"]; got != 1 {
		t.Fatalf("first ledger = %v, want a:1", first.Ledger())
	}

	// The first waiter returning its unit admits the second.
	submit(t, s, first, semset.Request{Ops: []semset.Op{semset.Sub("a", 1)}})
	if err := await(t, secondCh); err != nil {
		t.Fatalf("second waiter: %v", err)
	}
	if s.Pending() != 0 {
		t.Fatalf("pending = %d, want 0", s.Pending())
	}
	wantValue(t, s, "a", 2)
}

func TestOneChangeAdmitsTwoWaitersSequentially(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, map[string]int64{"a": 2})
	a := open(t, s, "a")
	b := open(t, s, "b")
	giver := open(t, s, "giver")

	chA := asyncSubmit(s, a, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}, Wait: true})
	waitPending(t, s, 1)
	chB := asyncSubmit(s, b, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}, Wait: true})
	waitPending(t, s, 2)
	pendingResult(t, chA, "waiter A")
	pendingResult(t, chB, "waiter B")

	// A single operation frees exactly two units. Each waiter needs one
	// free unit, so the first scan admits A and the rescan admits B.
	submit(t, s, giver, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 2)}})
	if err := await(t, chA); err != nil {
		t.Fatalf("waiter A: %v", err)
	}
	if err := await(t, chB); err != nil {
		t.Fatalf("waiter B: %v", err)
	}
	if s.Pending() != 0 {
		t.Fatalf("pending = %d after both admitted", s.Pending())
	}
	wantValue(t, s, "a", 2)
	if a.Ledger()["a"] != 1 || b.Ledger()["a"] != 1 {
		t.Fatalf("ledgers = %v/%v, want 1 each", a.Ledger(), b.Ledger())
	}
}

func TestArrivalOrderSelectsEarlierWaiter(t *testing.T) {
	s := newService(t, map[string]int64{"a": 1}, map[string]int64{"a": 1})
	early := open(t, s, "early")
	late := open(t, s, "late")
	releaser := open(t, s, "releaser")

	// One release makes both requests satisfiable: an earlier Take and a
	// later RequireZero. The earlier arrival must win.
	chEarly := asyncSubmit(s, early, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}, Wait: true})
	waitPending(t, s, 1)
	chLate := asyncSubmit(s, late, semset.Request{Ops: []semset.Op{semset.Zero("a")}, Wait: true})
	waitPending(t, s, 2)
	pendingResult(t, chEarly, "early waiter")
	pendingResult(t, chLate, "late waiter")

	submit(t, s, releaser, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 1)}})
	if err := await(t, chEarly); err != nil {
		t.Fatalf("early waiter: %v", err)
	}
	pendingResult(t, chLate, "late waiter after earlier take won")
	wantValue(t, s, "a", 1)

	submit(t, s, early, semset.Request{Ops: []semset.Op{semset.Sub("a", 1)}})
	if err := await(t, chLate); err != nil {
		t.Fatalf("late waiter: %v", err)
	}
	wantValue(t, s, "a", 0)
}

func TestZeroWaiterIsWoken(t *testing.T) {
	s := newService(t, map[string]int64{"a": 1}, map[string]int64{"a": 1})
	waiter := open(t, s, "zero-waiter")
	releaser := open(t, s, "releaser")

	ch := asyncSubmit(s, waiter, semset.Request{Ops: []semset.Op{semset.Zero("a")}, Wait: true})
	waitPending(t, s, 1)
	pendingResult(t, ch, "zero waiter")

	submit(t, s, releaser, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 1)}})
	if err := await(t, ch); err != nil {
		t.Fatalf("zero waiter: %v", err)
	}
	wantValue(t, s, "a", 0)
}

func TestZeroWaiterInsideGroupOnlyCommitsWholeGroup(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2, "b": 1}, map[string]int64{"b": 1})
	waiter := open(t, s, "group")
	releaser := open(t, s, "releaser")

	// The group takes a then requires b to be zero. Until b is released the
	// whole group (including the a-take) must stay invisible.
	ch := asyncSubmit(s, waiter, semset.Request{
		Ops:  []semset.Op{semset.Add("a", 2), semset.Zero("b")},
		Wait: true,
	})
	waitPending(t, s, 1)
	wantValue(t, s, "a", 0)
	wantValue(t, s, "b", 1)

	submit(t, s, releaser, semset.Request{Ops: []semset.Op{semset.SubPlain("b", 1)}})
	if err := await(t, ch); err != nil {
		t.Fatalf("group waiter: %v", err)
	}
	wantValue(t, s, "a", 2)
	wantValue(t, s, "b", 0)
}

func TestSameSessionQueuesThenDisconnects(t *testing.T) {
	s := newService(t, map[string]int64{"a": 3}, nil)
	sess := open(t, s, "gone")
	holder := open(t, s, "holder")

	// Fill the counter so the session's request must queue.
	submit(t, s, holder, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 3)}})
	wantValue(t, s, "a", 3)

	ch := asyncSubmit(s, sess, semset.Request{Ops: []semset.Op{semset.Add("a", 3)}, Wait: true})
	waitPending(t, s, 1)
	pendingResult(t, ch, "queued request")

	if err := s.CloseSession(sess); err != nil {
		t.Fatalf("CloseSession: %v", err)
	}
	err := await(t, ch)
	wantErrorIs(t, err, semset.ErrSessionClosed, "disconnected queued request")
	if s.Pending() != 0 {
		t.Fatalf("pending = %d, want 0 after disconnect", s.Pending())
	}
	wantValue(t, s, "a", 3)

	// The withdrawn request must not block later arrivals.
	if err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}}); err == nil {
		t.Fatalf("submission on a closed session succeeded")
	}
	other := open(t, s, "other")
	if err := s.Submit(other, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 3)}}); !errors.Is(err, semset.ErrInsufficient) {
		t.Fatalf("later arrival after withdrawal = %v, want ErrInsufficient (counter still full)", err)
	}
	wantValue(t, s, "a", 3)
	if s.Pending() != 0 {
		t.Fatalf("pending = %d, want 0", s.Pending())
	}
}

func TestDisconnectRefundWakesWaiter(t *testing.T) {
	s := newService(t, map[string]int64{"a": 5}, nil)
	holder := open(t, s, "holder") // owns 3 of the 5 units
	otherHolder := open(t, s, "other-holder")

	// Build the initial state through commits: 3 owned by holder, 2 owned
	// by otherHolder.
	submit(t, s, otherHolder, semset.Request{Ops: []semset.Op{semset.Add("a", 2)}})
	submit(t, s, holder, semset.Request{Ops: []semset.Op{semset.Add("a", 3)}})
	wantValue(t, s, "a", 5)

	waiter := open(t, s, "waiter")
	ch := asyncSubmit(s, waiter, semset.Request{Ops: []semset.Op{semset.Add("a", 2)}, Wait: true})
	waitPending(t, s, 1)
	pendingResult(t, ch, "waiter")

	// Disconnecting the holder refunds its net 3, lowering the held count to
	// 2 and making room for the waiter's 2.
	if err := s.CloseSession(holder); err != nil {
		t.Fatalf("CloseSession(holder): %v", err)
	}
	if err := await(t, ch); err != nil {
		t.Fatalf("waiter after refund: %v", err)
	}
	wantValue(t, s, "a", 4)
	if got := waiter.Ledger()["a"]; got != 2 {
		t.Fatalf("waiter ledger a = %d, want 2", got)
	}
}

func TestRefundClampsAtUpperBound(t *testing.T) {
	s := newService(t, map[string]int64{"a": 5}, map[string]int64{"a": 5})
	sess := open(t, s, "released-first")

	// The session releases all 5 units it never held as revoke-marked
	// deltas; the value drops to 0 and the ledger net is -5.
	submit(t, s, sess, semset.Request{Ops: []semset.Op{semset.Sub("a", 5)}})
	wantValue(t, s, "a", 0)

	filler := open(t, s, "filler")
	submit(t, s, filler, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 5)}})
	wantValue(t, s, "a", 5)

	// Refund would push the counter to 10; it must be clamped to capacity.
	if err := s.CloseSession(sess); err != nil {
		t.Fatalf("CloseSession: %v", err)
	}
	wantValue(t, s, "a", 5)
}

func TestRefundClampsAtLowerBound(t *testing.T) {
	s := newService(t, map[string]int64{"a": 5}, nil)
	sess := open(t, s, "holder")

	submit(t, s, sess, semset.Request{Ops: []semset.Op{semset.Add("a", 2)}})
	wantValue(t, s, "a", 2)

	// A non-revoke release empties the counter; the owned 2 can no longer
	// be refunded below zero, so the refund must clamp to 0.
	plain := open(t, s, "plain")
	submit(t, s, plain, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 2)}})
	wantValue(t, s, "a", 0)

	if err := s.CloseSession(sess); err != nil {
		t.Fatalf("CloseSession: %v", err)
	}
	wantValue(t, s, "a", 0)
}

func TestRefundIsAppliedOnceAndIdempotent(t *testing.T) {
	s := newService(t, map[string]int64{"a": 3}, nil)
	sess := open(t, s, "twice")
	plain := open(t, s, "plain")

	submit(t, s, sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}})
	submit(t, s, plain, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 1)}})
	wantValue(t, s, "a", 2)

	if err := s.CloseSession(sess); err != nil {
		t.Fatalf("first CloseSession: %v", err)
	}
	wantValue(t, s, "a", 1)
	if err := s.CloseSession(sess); err != nil {
		t.Fatalf("second CloseSession: %v", err)
	}
	wantValue(t, s, "a", 1)
}

func TestNetZeroLedgerDoesNotTouchValueOnDisconnect(t *testing.T) {
	s := newService(t, map[string]int64{"a": 3}, nil)
	sess := open(t, s, "balanced")
	plain := open(t, s, "plain")

	submit(t, s, sess, semset.Request{Ops: []semset.Op{semset.Add("a", 2), semset.Sub("a", 2)}})
	wantValue(t, s, "a", 0)
	if got := sess.Ledger(); len(got) != 0 {
		t.Fatalf("ledger = %v, want empty", got)
	}

	submit(t, s, plain, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 2)}})
	if err := s.CloseSession(sess); err != nil {
		t.Fatalf("CloseSession: %v", err)
	}
	wantValue(t, s, "a", 2)
}

func TestCancelledWaiterIsWithdrawn(t *testing.T) {
	s := newService(t, map[string]int64{"a": 1}, map[string]int64{"a": 1})
	sess := open(t, s, "cancelled")
	releaser := open(t, s, "releaser")

	ctx, cancel := context.WithCancel(context.Background())
	ch := asyncSubmitContext(ctx, s, sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}, Wait: true})
	waitPending(t, s, 1)

	cancel()
	if err := await(t, ch); !errors.Is(err, context.Canceled) {
		t.Fatalf("cancelled waiter = %v, want context.Canceled", err)
	}
	if s.Pending() != 0 {
		t.Fatalf("pending = %d after cancellation", s.Pending())
	}

	// The withdrawn request must not commit when a unit becomes available.
	submit(t, s, releaser, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 1)}})
	wantValue(t, s, "a", 0)
}

func TestServerCloseReleasesWaiters(t *testing.T) {
	s := newService(t, map[string]int64{"a": 1}, map[string]int64{"a": 1})
	sess := open(t, s, "blocked")

	ch := asyncSubmit(s, sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}, Wait: true})
	waitPending(t, s, 1)

	if err := s.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}
	if err := await(t, ch); !errors.Is(err, semset.ErrClosed) {
		t.Fatalf("waiter after service close = %v, want ErrClosed", err)
	}
	if _, err := s.OpenSession("late"); !errors.Is(err, semset.ErrClosed) {
		t.Fatalf("OpenSession after close = %v", err)
	}
	if err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}}); !errors.Is(err, semset.ErrClosed) {
		t.Fatalf("Submit after close = %v", err)
	}
}

func TestConcurrentRequestsAreAtomic(t *testing.T) {
	// Every request either takes one unit of both a and b or gives one
	// unit of both. The invariant a == b must therefore hold in every
	// observable snapshot; a torn request would expose a != b.
	s := newService(t, map[string]int64{"a": 4, "b": 4}, nil)

	var wg sync.WaitGroup
	stop := make(chan struct{})
	readErr := make(chan string, 1)
	go func() {
		for {
			select {
			case <-stop:
				return
			default:
			}
			snap := s.Snapshot()
			if snap["a"] != snap["b"] {
				select {
				case readErr <- "observed torn snapshot":
				default:
				}
				return
			}
		}
	}()

	const goroutines = 8
	for g := 0; g < goroutines; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			sess, err := s.OpenSession("worker")
			if err != nil {
				return
			}
			defer s.CloseSession(sess)
			for i := 0; i < 50; i++ {
				req := semset.Request{Ops: []semset.Op{semset.Add("a", 1), semset.Add("b", 1)}}
				if i%2 == 1 {
					req = semset.Request{Ops: []semset.Op{semset.Sub("a", 1), semset.Sub("b", 1)}}
				}
				req.Wait = true
				_ = s.Submit(sess, req)
			}
		}(g)
	}
	wg.Wait()
	close(stop)

	select {
	case msg := <-readErr:
		t.Fatalf("atomicity violated: %s", msg)
	default:
	}
	snap := s.Snapshot()
	if snap["a"] != 0 || snap["b"] != 0 {
		t.Fatalf("final snapshot = %v, want zeros", snap)
	}
}

// TestConcurrentSessionsAcquireAndRelease runs many sessions against the
// same counters without waiting; every request must either succeed cleanly
// or fail with a bounds error, and the final counters must equal the sum
// of all committed deltas.
func TestConcurrentSessionsAcquireAndRelease(t *testing.T) {
	s := newService(t, map[string]int64{"a": 16, "b": 16}, nil)
	var wg sync.WaitGroup
	results := make(chan error, 64)

	for i := 0; i < 16; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			sess, err := s.OpenSession("worker")
			if err != nil {
				results <- err
				return
			}
			if err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}}); err != nil {
				results <- fmt.Errorf("acquire a: %w", err)
				return
			}
			if err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Add("b", 1)}}); err != nil {
				results <- fmt.Errorf("acquire b: %w", err)
				return
			}
			if err := s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Sub("a", 1), semset.Sub("b", 1)}}); err != nil {
				results <- fmt.Errorf("release: %w", err)
				return
			}
			results <- s.CloseSession(sess)
		}()
	}

	wg.Wait()
	close(results)
	for err := range results {
		if err != nil {
			t.Fatalf("concurrent session failed: %v", err)
		}
	}
	wantValue(t, s, "a", 0)
	wantValue(t, s, "b", 0)
	if s.Pending() != 0 {
		t.Fatalf("pending = %d, want 0", s.Pending())
	}
}

// TestQueuedRequestsFromManySessionsAllProgress queues more requests than
// the capacity and feeds them one unit at a time; every queued request must
// eventually commit and the final value must equal the capacity.
func TestQueuedRequestsFromManySessionsAllProgress(t *testing.T) {
	const n = 8
	s := newService(t, map[string]int64{"a": n}, nil)
	holder := open(t, s, "holder")
	submit(t, s, holder, semset.Request{Ops: []semset.Op{semset.AddPlain("a", n)}})
	wantValue(t, s, "a", n)

	results := make(chan error, n)
	for i := 0; i < n; i++ {
		go func() {
			sess, err := s.OpenSession("waiter")
			if err != nil {
				results <- err
				return
			}
			results <- s.Submit(sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}, Wait: true})
		}()
	}
	waitPending(t, s, n)

	for i := 0; i < n; i++ {
		submit(t, s, holder, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 1)}})
	}
	for i := 0; i < n; i++ {
		if err := await(t, results); err != nil {
			t.Fatalf("queued waiter %d: %v", i, err)
		}
	}
	if s.Pending() != 0 {
		t.Fatalf("pending = %d, want 0", s.Pending())
	}
	wantValue(t, s, "a", n)
}
