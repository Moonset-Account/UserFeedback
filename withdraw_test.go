package predlock_test

import (
	"testing"

	"predlock"
)

// TestWithdrawSingleIntention covers the "单独撤回 ... 意向" path: one
// request of a transaction can be withdrawn by id, releasing its lock or
// cancelling its wait, and the remaining blocking graph drives wakeups.
func TestWithdrawSingleIntention(t *testing.T) {
	m := predlock.NewManager()
	apply(t, m, predlock.BeginEvent("T1"))
	apply(t, m, predlock.BeginEvent("T2"))
	apply(t, m, predlock.BeginEvent("T3"))

	// Q1 protects [10,20]; I1 by T2 waits on it.
	apply(t, m, predlock.QueryEvent("T1", "Q1", predlock.Range(10, false, 20, false)))
	r := apply(t, m, predlock.InsertEvent("T2", "I1", 15))
	assertWait(t, r, "T2", "I1", []string{"Q1"})

	// Withdraw Q1 alone: I1 wakes; Q1 is reported released.
	r = apply(t, m, predlock.WithdrawIntentionEvent("T1", "Q1"))
	assertStringSet(t, r.Released, []string{"Q1"}, "withdraw Q1 released")
	assertGranted(t, r, "I1", "T2")
	assertProceeding(t, r, []string{"T2"})
	if len(r.Waiting) != 0 {
		t.Fatalf("expected I1 woken, waiting=%+v", r.Waiting)
	}

	// A new query Q3 blocks T3's pending insert; withdrawing the pending
	// intention itself cancels the wait without releasing Q3.
	apply(t, m, predlock.QueryEvent("T1", "Q3", predlock.Range(25, false, 35, false)))
	r = apply(t, m, predlock.InsertEvent("T3", "I3", 30))
	assertWait(t, r, "T3", "I3", []string{"Q3"})

	r = apply(t, m, predlock.WithdrawIntentionEvent("T3", "I3"))
	assertStringSet(t, r.Withdrawn, []string{"I3"}, "withdraw pending I3")
	if len(r.Released) != 0 {
		t.Fatalf("withdrawing pending op reported released %v", r.Released)
	}
	if len(r.Waiting) != 0 {
		t.Fatalf("wait queue should be empty, got %+v", r.Waiting)
	}
	granted := m.GrantedRequests()
	ids := map[string]bool{}
	for _, g := range granted {
		ids[g.RequestID] = true
	}
	if !ids["Q3"] || !ids["I1"] || ids["I3"] || ids["Q1"] {
		t.Fatalf("granted set after withdrawals = %v; want Q3 and I1 only", ids)
	}

	// Authorization / lifecycle errors.
	if err := applyErr(m, predlock.WithdrawIntentionEvent("T1", "I1")); err == nil {
		t.Fatal("T1 must not withdraw T2's I1")
	}
	if err := applyErr(m, predlock.WithdrawIntentionEvent("T1", "NOPE")); err == nil {
		t.Fatal("withdrawing unknown request should fail")
	}
	if err := applyErr(m, predlock.WithdrawIntentionEvent("T1", "Q1")); err == nil {
		t.Fatal("withdrawing an already withdrawn request should fail")
	}
	if err := applyErr(m, predlock.WithdrawIntentionEvent("ghost", "Q3")); err == nil {
		t.Fatal("withdraw by unknown txn should fail")
	}

	apply(t, m, predlock.CommitEvent("T1")) // releases Q3
	apply(t, m, predlock.CommitEvent("T2")) // releases I1
	apply(t, m, predlock.CommitEvent("T3"))
}

// TestWithdrawThenSavepointInterplay ensures withdrawing one intention does
// not confuse savepoint cutoff accounting for the same transaction.
func TestWithdrawThenSavepointInterplay(t *testing.T) {
	m := predlock.NewManager()
	apply(t, m, predlock.BeginEvent("T1"))
	apply(t, m, predlock.BeginEvent("T2"))

	apply(t, m, predlock.SavepointEvent("T1", "sp"))
	apply(t, m, predlock.QueryEvent("T1", "QA", predlock.Range(1, false, 10, false)))
	apply(t, m, predlock.QueryEvent("T1", "QB", predlock.Range(20, false, 30, false)))

	r := apply(t, m, predlock.InsertEvent("T2", "IA", 5))
	assertWait(t, r, "T2", "IA", []string{"QA"})
	r = apply(t, m, predlock.InsertEvent("T2", "IB", 25))
	assertWait(t, r, "T2", "IB", []string{"QB"})

	// Withdraw QA individually -> IA wakes; QB and IB remain.
	r = apply(t, m, predlock.WithdrawIntentionEvent("T1", "QA"))
	assertGranted(t, r, "IA", "T2")
	assertWait(t, r, "T2", "IB", []string{"QB"})

	// Roll back the savepoint: QB (still alive, after sp) is released and IB
	// wakes. QA is already gone and must not appear again.
	r = apply(t, m, predlock.RollbackToSavepointEvent("T1", "sp"))
	assertStringSet(t, r.Released, []string{"QB"}, "savepoint rollback releases remaining QB")
	assertGranted(t, r, "IB", "T2")
	if len(r.Waiting) != 0 {
		t.Fatalf("expected all waiters clear, got %+v", r.Waiting)
	}

	// Final commit of T1 reports nothing stale.
	r = apply(t, m, predlock.CommitEvent("T1"))
	if len(r.Released) != 0 {
		t.Fatalf("commit T1 stale releases: %v", r.Released)
	}
	apply(t, m, predlock.CommitEvent("T2"))
}
