package semset_test

import (
	"errors"
	"sync"
	"testing"

	"semset"
)

// TestSameSessionQueuesAfterHoldingThenDisconnects covers the requested
// interleaving: one session already owns units, a later request of the
// same session must queue, and then the session disconnects. The queued
// request must be withdrawn and the held units refunded by net amount.
func TestSameSessionQueuesAfterHoldingThenDisconnects(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, nil)
	sess := open(t, s, "session")
	blocker := open(t, s, "blocker")

	submit(t, s, sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}})
	submit(t, s, blocker, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 1)}})
	wantValue(t, s, "a", 2)

	ch := asyncSubmit(s, sess, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}, Wait: true})
	waitPending(t, s, 1)
	pendingResult(t, ch, "queued same-session request")

	if err := s.CloseSession(sess); err != nil {
		t.Fatalf("CloseSession: %v", err)
	}
	if err := await(t, ch); !errors.Is(err, semset.ErrSessionClosed) {
		t.Fatalf("queued request after disconnect = %v, want ErrSessionClosed", err)
	}
	// Only the session's own unit is refunded; the blocker's unit remains.
	wantValue(t, s, "a", 1)
	if s.Pending() != 0 {
		t.Fatalf("pending = %d, want 0", s.Pending())
	}

	// The refunded unit is immediately usable by a fresh arrival.
	late := open(t, s, "late")
	submit(t, s, late, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}})
	wantValue(t, s, "a", 2)
}

// TestDisconnectRefundsNetAmount verifies that the refund is the net of
// the session's revoke-marked deltas, not a replay of each request.
func TestDisconnectRefundsNetAmount(t *testing.T) {
	s := newService(t, map[string]int64{"a": 4, "b": 4}, nil)
	sess := open(t, s, "net")
	plain := open(t, s, "plain")

	submit(t, s, sess, semset.Request{Ops: []semset.Op{
		semset.Add("a", 2), semset.Sub("a", 1), // net +1 on a
		semset.Add("b", 1), // net +1 on b
	}})
	wantValue(t, s, "a", 1)
	wantValue(t, s, "b", 1)
	if got := sess.Ledger(); got["a"] != 1 || got["b"] != 1 {
		t.Fatalf("ledger = %v, want a:1 b:1", got)
	}

	submit(t, s, plain, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 3)}})
	wantValue(t, s, "a", 4)

	if err := s.CloseSession(sess); err != nil {
		t.Fatalf("CloseSession: %v", err)
	}
	wantValue(t, s, "a", 3)
	wantValue(t, s, "b", 0)
}

// TestZeroWaiterWokenByDisconnect checks that the disconnect refund is a
// value change that rescans the queue and wakes a zero condition.
func TestZeroWaiterWokenByDisconnect(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, nil)
	holder := open(t, s, "holder")
	waiter := open(t, s, "waiter")

	submit(t, s, holder, semset.Request{Ops: []semset.Op{semset.Add("a", 2)}})
	wantValue(t, s, "a", 2)

	ch := asyncSubmit(s, waiter, semset.Request{Ops: []semset.Op{semset.Zero("a")}, Wait: true})
	waitPending(t, s, 1)
	pendingResult(t, ch, "zero waiter")

	if err := s.CloseSession(holder); err != nil {
		t.Fatalf("CloseSession(holder): %v", err)
	}
	if err := await(t, ch); err != nil {
		t.Fatalf("zero waiter after refund: %v", err)
	}
	wantValue(t, s, "a", 0)
}

// TestHeadBlockedDoesNotStarveLaterSatisfiable documents the scan rule:
// an unsatisfiable waiter earlier in the queue does not prevent a later
// satisfiable waiter from committing.
func TestHeadBlockedDoesNotStarveLaterSatisfiable(t *testing.T) {
	s := newService(t, map[string]int64{"a": 3, "b": 1}, nil)
	bigWaiter := open(t, s, "big")
	smallWaiter := open(t, s, "small")
	holder := open(t, s, "holder")
	releaser := open(t, s, "releaser")

	// Hold all of both counters so both waiters must queue.
	submit(t, s, holder, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 3), semset.AddPlain("b", 1)}})
	wantValue(t, s, "a", 3)
	wantValue(t, s, "b", 1)

	bigCh := asyncSubmit(s, bigWaiter, semset.Request{
		Ops:  []semset.Op{semset.Add("a", 1), semset.Add("b", 1)},
		Wait: true,
	})
	waitPending(t, s, 1)
	smallCh := asyncSubmit(s, smallWaiter, semset.Request{
		Ops:  []semset.Op{semset.Add("a", 1)},
		Wait: true,
	})
	waitPending(t, s, 2)
	pendingResult(t, bigCh, "blocked waiter")
	pendingResult(t, smallCh, "small waiter")

	// b stays full but a is freed; small can commit even though big, its
	// predecessor, cannot.
	submit(t, s, releaser, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 2)}})
	if err := await(t, smallCh); err != nil {
		t.Fatalf("small waiter: %v", err)
	}
	pendingResult(t, bigCh, "blocked waiter after small admitted")
	wantValue(t, s, "a", 2)
	wantValue(t, s, "b", 1)

	submit(t, s, releaser, semset.Request{Ops: []semset.Op{semset.SubPlain("b", 1)}})
	if err := await(t, bigCh); err != nil {
		t.Fatalf("blocked waiter after b freed: %v", err)
	}
	wantValue(t, s, "a", 3)
	wantValue(t, s, "b", 1)
	_ = holder
}

// TestSingleChangeAdmitsMixedWaiters covers one value change admitting a
// take waiter and then a zero waiter one after the other.
func TestSingleChangeAdmitsMixedWaiters(t *testing.T) {
	s := newService(t, map[string]int64{"a": 2}, map[string]int64{"a": 2})
	taker := open(t, s, "taker")
	zeroWaiter := open(t, s, "zero")
	giver := open(t, s, "giver")

	chTake := asyncSubmit(s, taker, semset.Request{Ops: []semset.Op{semset.Add("a", 1)}, Wait: true})
	waitPending(t, s, 1)
	chZero := asyncSubmit(s, zeroWaiter, semset.Request{Ops: []semset.Op{semset.Zero("a")}, Wait: true})
	waitPending(t, s, 2)
	pendingResult(t, chTake, "taker")
	pendingResult(t, chZero, "zero waiter")

	// a drops 2 -> 0. The taker takes one (a=1); the zero waiter cannot go
	// yet, so it must stay queued. Then the taker's own give brings a back
	// to 0 and wakes the zero waiter.
	submit(t, s, giver, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 2)}})
	if err := await(t, chTake); err != nil {
		t.Fatalf("taker: %v", err)
	}
	pendingResult(t, chZero, "zero waiter while a=1")
	wantValue(t, s, "a", 1)

	if err := s.Submit(taker, semset.Request{Ops: []semset.Op{semset.Sub("a", 1)}}); err != nil {
		t.Fatalf("taker give: %v", err)
	}
	if err := await(t, chZero); err != nil {
		t.Fatalf("zero waiter: %v", err)
	}
	wantValue(t, s, "a", 0)
}

// TestQueuedRequestIsInsulatedFromCallerMutation checks that mutating the
// caller's op slice after a request is queued does not change what the
// waiter eventually executes.
func TestQueuedRequestIsInsulatedFromCallerMutation(t *testing.T) {
	s := newService(t, map[string]int64{"a": 1}, nil)
	holder := open(t, s, "holder")
	sess := open(t, s, "sess")

	submit(t, s, holder, semset.Request{Ops: []semset.Op{semset.AddPlain("a", 1)}})

	ops := []semset.Op{semset.Add("a", 1)}
	ch := asyncSubmit(s, sess, semset.Request{Ops: ops, Wait: true})
	waitPending(t, s, 1)
	ops[0] = semset.Zero("a") // mutate the caller's backing array

	submit(t, s, holder, semset.Request{Ops: []semset.Op{semset.SubPlain("a", 1)}})
	if err := await(t, ch); err != nil {
		t.Fatalf("queued request: %v", err)
	}
	wantValue(t, s, "a", 1)
	if got := sess.Ledger()["a"]; got != 1 {
		t.Fatalf("ledger = %v, want a:1 (original op must have run)", sess.Ledger())
	}
}

// TestConcurrentSnapshotsNeverSeeIntermediates hammers a single request
// that transiently passes through zero on the same counter; observers must
// always see either the pre- or post-commit value, never the middle.
func TestConcurrentSnapshotsNeverSeeIntermediates(t *testing.T) {
	s := newService(t, map[string]int64{"a": 1}, map[string]int64{"a": 1})
	worker := open(t, s, "worker")

	var wg sync.WaitGroup
	stop := make(chan struct{})
	bad := make(chan int64, 1)
	wg.Add(1)
	go func() {
		defer wg.Done()
		for {
			select {
			case <-stop:
				return
			default:
			}
			if v, _ := s.Value("a"); v != 0 && v != 1 {
				select {
				case bad <- v:
				default:
				}
				return
			}
		}
	}()

	for i := 0; i < 500; i++ {
		// 1 -> 0 -> 1 within one request; commit must be a single step.
		req := semset.Request{Ops: []semset.Op{semset.Sub("a", 1), semset.Add("a", 1)}}
		_ = s.Submit(worker, req)
	}
	close(stop)
	wg.Wait()

	select {
	case v := <-bad:
		t.Fatalf("observed intermediate counter value %d", v)
	default:
	}
	if v, _ := s.Value("a"); v != 1 {
		t.Fatalf("final a = %d, want 1", v)
	}
}
