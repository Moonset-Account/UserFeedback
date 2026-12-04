package predlock_test

import (
	"testing"

	"predlock"
)

// TestBasicQueryBlocksInsertByActualCandidateKey verifies the core rule: a
// registered read predicate blocks an insert intention exactly when the
// candidate key falls inside the logical range, and the report names the
// blocking query number.
func TestBasicQueryBlocksInsertByActualCandidateKey(t *testing.T) {
	m := predlock.NewManager()
	apply(t, m, predlock.BeginEvent("Tq"))
	apply(t, m, predlock.BeginEvent("Ti"))

	r := apply(t, m, predlock.QueryEvent("Tq", "Q1", predlock.Range(10, false, 20, false)))
	assertGranted(t, r, "Q1", "Tq")
	assertProceeding(t, r, []string{"Tq"})

	// Boundary keys with closed endpoints are covered.
	r = apply(t, m, predlock.InsertEvent("Ti", "I-low", 10))
	assertWait(t, r, "Ti", "I-low", []string{"Q1"})

	r = apply(t, m, predlock.InsertEvent("Ti", "I-high", 20))
	assertWait(t, r, "Ti", "I-high", []string{"Q1"})

	// Interior key blocked.
	r = apply(t, m, predlock.InsertEvent("Ti", "I-mid", 15))
	assertWait(t, r, "Ti", "I-mid", []string{"Q1"})

	// Outside keys proceed.
	r = apply(t, m, predlock.InsertEvent("Ti", "I-below", 9))
	assertGranted(t, r, "I-below", "Ti")
	assertProceeding(t, r, []string{"Ti"})

	r = apply(t, m, predlock.InsertEvent("Ti", "I-above", 21))
	assertGranted(t, r, "I-above", "Ti")

	// The waiting snapshot exposed by the manager agrees with step results.
	ws := m.Waiters()
	if len(ws) != 3 {
		t.Fatalf("manager.Waiters() len = %d, want 3: %+v", len(ws), ws)
	}
	qmap := map[string][]string{}
	for _, w := range ws {
		qmap[w.RequestID] = w.BlockingQueryIDs()
	}
	assertStringSet(t, qmap["I-low"], []string{"Q1"}, "I-low blockers")
	assertStringSet(t, qmap["I-high"], []string{"Q1"}, "I-high blockers")
	assertStringSet(t, qmap["I-mid"], []string{"Q1"}, "I-mid blockers")

	// Releasing the query wakes every waiter; FIFO grant order follows
	// registration order of the pending queue.
	r = apply(t, m, predlock.CommitEvent("Tq"))
	if len(r.Released) != 1 || r.Released[0] != "Q1" {
		t.Fatalf("commit Tq released = %v, want [Q1]", r.Released)
	}
	gotIDs := make([]string, 0, len(r.Granted))
	for _, g := range r.Granted {
		gotIDs = append(gotIDs, g.RequestID)
	}
	wantIDs := []string{"I-low", "I-high", "I-mid"}
	if len(gotIDs) != 3 || gotIDs[0] != wantIDs[0] || gotIDs[1] != wantIDs[1] || gotIDs[2] != wantIDs[2] {
		t.Fatalf("wake grant order = %v, want %v", gotIDs, wantIDs)
	}
	assertProceeding(t, r, []string{"Ti"}) // same txn owns all three waiters
	if len(r.Waiting) != 0 {
		t.Fatalf("expected no waiters after Q1 release, got %+v", r.Waiting)
	}
}

// TestOpenEndpointsAreEvaluatedPerCandidateKey checks all four endpoint
// openness combinations on the boundary candidate keys.
func TestOpenEndpointsAreEvaluatedPerCandidateKey(t *testing.T) {
	events := []predlock.Event{
		predlock.BeginEvent("Tq"),
		predlock.BeginEvent("Ti"),
		predlock.QueryEvent("Tq", "Q-open-open", predlock.Range(10, true, 20, true)),
		predlock.InsertEvent("Ti", "a10", 10),
		predlock.InsertEvent("Ti", "a11", 11),
		predlock.InsertEvent("Ti", "a20", 20),
		predlock.QueryEvent("Tq", "Q-closed-closed", predlock.Range(30, false, 40, false)),
		predlock.InsertEvent("Ti", "b30", 30),
		predlock.InsertEvent("Ti", "b40", 40),
		predlock.QueryEvent("Tq", "Q-half", predlock.Range(50, false, 60, true)),
		predlock.InsertEvent("Ti", "c50", 50),
		predlock.InsertEvent("Ti", "c60", 60),
	}
	results := mustReplay(t, events)

	byOp := map[string]predlock.StepResult{}
	for _, r := range results {
		byOp[r.Event.ID] = r
	}
	assertGranted(t, byOp["a10"], "a10", "Ti") // (10,20) excludes low boundary
	assertWait(t, byOp["a11"], "Ti", "a11", []string{"Q-open-open"})
	assertGranted(t, byOp["a20"], "a20", "Ti") // (10,20) excludes high boundary

	assertWait(t, byOp["b30"], "Ti", "b30", []string{"Q-closed-closed"}) // [30,40]
	assertWait(t, byOp["b40"], "Ti", "b40", []string{"Q-closed-closed"})

	assertWait(t, byOp["c50"], "Ti", "c50", []string{"Q-half"}) // [50,60) includes low
	assertGranted(t, byOp["c60"], "c60", "Ti")                  // excludes high
}

// TestSharedGapPartialCoverage is the task's central regression scenario:
// two queries live inside the SAME physical gap but each covers only a part
// of its keys. Conflict evaluation is per predicate membership, never per
// physical gap; releasing one query must not leave unrelated inserts waiting
// on it.
func TestSharedGapPartialCoverage(t *testing.T) {
	layout := predlock.NewLayout(predlock.LeafPage{ID: "p1", Keys: []predlock.Key{10, 100}})
	m := predlock.NewManagerWithLayout(layout)

	if g, ok := findGap(m.Layout(), "gap(10,100)"); !ok || g.Page != "p1" {
		t.Fatalf("expected shared physical gap gap(10,100) owned by p1, got ok=%v %+v", ok, g)
	}

	for _, txn := range []string{"T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8", "T9", "T10", "T11", "T12"} {
		apply(t, m, predlock.BeginEvent(txn))
	}

	// Q1 covers the left partial range (10,30); Q2 covers the right partial
	// range [70,100). Both are logical sub-ranges of the one physical gap
	// (10,100); the middle [30,70) is covered by neither.
	r := apply(t, m, predlock.QueryEvent("T1", "Q1", predlock.Range(10, true, 30, true)))
	assertGranted(t, r, "Q1", "T1")
	r = apply(t, m, predlock.QueryEvent("T2", "Q2", predlock.Range(70, false, 100, true)))
	assertGranted(t, r, "Q2", "T2")

	// Left region: blocked only by Q1.
	r = apply(t, m, predlock.InsertEvent("T3", "I11", 11))
	assertWait(t, r, "T3", "I11", []string{"Q1"})

	// Boundary and uncovered-middle candidate keys proceed immediately,
	// proving the manager does not take a coarse lock on the whole gap.
	r = apply(t, m, predlock.InsertEvent("T4", "I30", 30)) // Q1 high is open
	assertGranted(t, r, "I30", "T4")
	assertProceeding(t, r, []string{"T4"})

	r = apply(t, m, predlock.InsertEvent("T5", "I60", 60)) // uncovered hole
	assertGranted(t, r, "I60", "T5")

	// Right region: blocked only by Q2, including its closed low boundary.
	r = apply(t, m, predlock.InsertEvent("T6", "I70", 70))
	assertWait(t, r, "T6", "I70", []string{"Q2"})

	r = apply(t, m, predlock.InsertEvent("T7", "I99", 99))
	assertWait(t, r, "T7", "I99", []string{"Q2"})

	// Physical boundary keys at the edges of the shared gap are tested with
	// the query endpoint openness, not with gap identity.
	r = apply(t, m, predlock.InsertEvent("T8", "I10", 10)) // Q1 low open
	assertGranted(t, r, "I10", "T8")
	r = apply(t, m, predlock.InsertEvent("T9", "I100", 100)) // Q2 high open
	assertGranted(t, r, "I100", "T9")

	// Release Q1: exactly the Q1 waiter wakes; Q2 waiters remain blocked by
	// the remaining relationship, and no waiter may still name Q1.
	r = apply(t, m, predlock.CommitEvent("T1"))
	if len(r.Released) != 1 || r.Released[0] != "Q1" {
		t.Fatalf("release Q1: Released=%v want [Q1]", r.Released)
	}
	assertGranted(t, r, "I11", "T3")
	assertProceeding(t, r, []string{"T3"})
	assertWait(t, r, "T6", "I70", []string{"Q2"})
	assertWait(t, r, "T7", "I99", []string{"Q2"})
	for _, w := range r.Waiting {
		for _, q := range w.BlockingQueryIDs() {
			if q == "Q1" {
				t.Fatalf("after Q1 release, waiter %s/%s still blocked by released Q1", w.TxnID, w.RequestID)
			}
		}
	}
	qmap := r.WaitingQueryMap()
	assertStringSet(t, qmap["T6"], []string{"Q2"}, "T6 query blockers after Q1 release")
	assertStringSet(t, qmap["T7"], []string{"Q2"}, "T7 query blockers after Q1 release")

	// An unrelated insert in the uncovered middle of the same physical gap
	// must be continuable now (and would have been fine even before Q1 went
	// away — asserted above with I60; here it is asserted after the release
	// interleaving as well).
	r = apply(t, m, predlock.InsertEvent("T10", "I40", 40))
	assertGranted(t, r, "I40", "T10")
	assertProceeding(t, r, []string{"T10"})

	// Keys that belonged to the released Q1 logical range are now free.
	r = apply(t, m, predlock.InsertEvent("T11", "I29", 29))
	assertGranted(t, r, "I29", "T11")

	// A key in the still-registered Q2 range keeps waiting on Q2 only.
	r = apply(t, m, predlock.InsertEvent("T12", "I80", 80))
	assertWait(t, r, "T12", "I80", []string{"Q2"})

	// Release Q2: remaining waiters wake in queue order.
	r = apply(t, m, predlock.CommitEvent("T2"))
	wantGrantOrder := []string{"I70", "I99", "I80"}
	gotOrder := make([]string, 0, len(r.Granted))
	for _, g := range r.Granted {
		gotOrder = append(gotOrder, g.RequestID)
	}
	if len(gotOrder) != 3 {
		t.Fatalf("Q2 release granted %v, want %v", r.Granted, wantGrantOrder)
	}
	for i, want := range wantGrantOrder {
		if gotOrder[i] != want {
			t.Fatalf("wake order = %v, want %v", gotOrder, wantGrantOrder)
		}
	}
	assertProceeding(t, r, []string{"T6", "T7", "T12"})
	if len(r.Waiting) != 0 {
		t.Fatalf("no waiters expected after Q2 release, got %+v", r.Waiting)
	}
}

// TestOverlappingPredicatesWakeByRemainingBlockers covers queries that overlap
// and a waiter blocked by both: releasing one query must leave the waiter
// waiting on the other; only the final release wakes it.
func TestOverlappingPredicatesWakeByRemainingBlockers(t *testing.T) {
	m := predlock.NewManager()
	apply(t, m, predlock.BeginEvent("T1"))
	apply(t, m, predlock.BeginEvent("T2"))
	apply(t, m, predlock.BeginEvent("T3"))

	apply(t, m, predlock.QueryEvent("T1", "QA", predlock.Range(10, false, 50, false))) // [10,50]
	apply(t, m, predlock.QueryEvent("T2", "QB", predlock.Range(40, false, 80, false))) // [40,80]

	r := apply(t, m, predlock.InsertEvent("T3", "IX", 45)) // in overlap [40,50]
	assertWait(t, r, "T3", "IX", []string{"QA", "QB"})     // registration order

	r = apply(t, m, predlock.InsertEvent("T3", "I20", 20))
	assertWait(t, r, "T3", "I20", []string{"QA"})

	r = apply(t, m, predlock.InsertEvent("T3", "I60", 60))
	assertWait(t, r, "T3", "I60", []string{"QB"})

	// Release QA: IX still has QB as a remaining blocker; I20's only blocker
	// was QA, so I20 wakes and T3 is the proceeding transaction.
	r = apply(t, m, predlock.CommitEvent("T1"))
	assertProceeding(t, r, []string{"T3"})
	assertWait(t, r, "T3", "IX", []string{"QB"})
	assertWait(t, r, "T3", "I60", []string{"QB"})
	// I20's only blocker was QA -> it wakes.
	assertGranted(t, r, "I20", "T3")
	got := map[string]bool{}
	for _, g := range r.Granted {
		got[g.RequestID] = true
	}
	if !got["I20"] || got["IX"] || got["I60"] {
		t.Fatalf("after QA release grants = %v, want only I20", r.Granted)
	}

	// Release QB: IX and I60 wake (queue order IX before I60).
	r = apply(t, m, predlock.CommitEvent("T2"))
	gotOrder := []string{}
	for _, g := range r.Granted {
		gotOrder = append(gotOrder, g.RequestID)
	}
	if len(gotOrder) != 2 || gotOrder[0] != "IX" || gotOrder[1] != "I60" {
		t.Fatalf("after QB release grant order = %v, want [IX I60]", gotOrder)
	}
	assertProceeding(t, r, []string{"T3"})
	if len(r.Waiting) != 0 {
		t.Fatalf("expected all clear, waiting=%+v", r.Waiting)
	}
}

// TestSavepointRollbackWithdrawsOnlyLaterIntentions verifies savepoint scoping:
// read constraints and insert intentions registered after a savepoint are
// withdrawn; earlier ones survive and keep blocking; wakeups follow the
// remaining blocking graph.
func TestSavepointRollbackWithdrawsOnlyLaterIntentions(t *testing.T) {
	m := predlock.NewManager()
	apply(t, m, predlock.BeginEvent("T1"))
	apply(t, m, predlock.BeginEvent("T2"))
	apply(t, m, predlock.BeginEvent("T3"))

	r := apply(t, m, predlock.SavepointEvent("T1", "sp1"))
	assertProceeding(t, r, []string{"T1"})

	apply(t, m, predlock.QueryEvent("T1", "Q1", predlock.Range(10, false, 20, false)))
	apply(t, m, predlock.SavepointEvent("T1", "sp2"))
	apply(t, m, predlock.QueryEvent("T1", "Q2", predlock.Range(30, false, 40, false)))

	r = apply(t, m, predlock.InsertEvent("T2", "I1", 15))
	assertWait(t, r, "T2", "I1", []string{"Q1"})
	r = apply(t, m, predlock.InsertEvent("T3", "I2", 35))
	assertWait(t, r, "T3", "I2", []string{"Q2"})

	// Roll back to sp2: Q2 (after sp2) is withdrawn; Q1 (before sp2) stays.
	r = apply(t, m, predlock.RollbackToSavepointEvent("T1", "sp2"))
	assertStringSet(t, r.Released, []string{"Q2"}, "rollback sp2 released")
	if len(r.Withdrawn) != 0 {
		t.Fatalf("expected no withdrawn pending ops, got %v", r.Withdrawn)
	}
	assertGranted(t, r, "I2", "T3") // I2's only blocker Q2 is gone
	assertProceeding(t, r, []string{"T3"})
	assertWait(t, r, "T2", "I1", []string{"Q1"})

	// The savepoint marker survives rollback; rolling back to sp1 removes Q1.
	r = apply(t, m, predlock.RollbackToSavepointEvent("T1", "sp1"))
	assertStringSet(t, r.Released, []string{"Q1"}, "rollback sp1 released")
	assertGranted(t, r, "I1", "T2")
	assertProceeding(t, r, []string{"T2"})
	if len(r.Waiting) != 0 {
		t.Fatalf("expected no waiters, got %+v", r.Waiting)
	}

	// Committing the transactions afterwards must not re-report the already
	// removed queries (regression for double-cleanup).
	r = apply(t, m, predlock.CommitEvent("T1"))
	if len(r.Released) != 0 {
		t.Fatalf("commit T1 after savepoint rollbacks released stale ids %v", r.Released)
	}
	apply(t, m, predlock.CommitEvent("T2"))
	apply(t, m, predlock.CommitEvent("T3"))
}

// TestSavepointRollbackWithdrawsPendingIntention checks that a request still
// waiting when rolled back to a savepoint after its registration is withdrawn
// rather than left in the queue.
func TestSavepointRollbackWithdrawsPendingIntention(t *testing.T) {
	m := predlock.NewManager()
	apply(t, m, predlock.BeginEvent("Tq"))
	apply(t, m, predlock.BeginEvent("Ts"))
	apply(t, m, predlock.QueryEvent("Tq", "QX", predlock.Range(40, false, 60, false)))

	apply(t, m, predlock.SavepointEvent("Ts", "s1"))
	r := apply(t, m, predlock.InsertEvent("Ts", "IW", 50))
	assertWait(t, r, "Ts", "IW", []string{"QX"})

	r = apply(t, m, predlock.RollbackToSavepointEvent("Ts", "s1"))
	assertStringSet(t, r.Withdrawn, []string{"IW"}, "withdrawn")
	if len(r.Released) != 0 {
		t.Fatalf("pending intention rollback released %v", r.Released)
	}
	if len(r.Waiting) != 0 {
		t.Fatalf("wait queue should be empty, got %+v", r.Waiting)
	}
	if ws := m.Waiters(); len(ws) != 0 {
		t.Fatalf("manager waiters = %+v", ws)
	}
	granted := m.GrantedRequests()
	if len(granted) != 1 || granted[0].RequestID != "QX" {
		t.Fatalf("only QX should remain granted, got %+v", granted)
	}

	// Releasing the savepoint marker does not release locks; rollback to a
	// released savepoint is now a validation error.
	apply(t, m, predlock.ReleaseSavepointEvent("Ts", "s1"))
	if err := applyErr(m, predlock.RollbackToSavepointEvent("Ts", "s1")); err == nil {
		t.Fatal("rollback to released savepoint should fail")
	}
	apply(t, m, predlock.CommitEvent("Tq"))
	apply(t, m, predlock.CommitEvent("Ts"))
}

// TestOwnIntentionsDoNotBlockAndReadsWaitWrites checks re-entrancy within a
// transaction and the symmetric read-vs-write conflict path.
func TestOwnIntentionsDoNotBlockAndReadsWaitWrites(t *testing.T) {
	m := predlock.NewManager()
	apply(t, m, predlock.BeginEvent("T1"))
	apply(t, m, predlock.BeginEvent("T2"))

	// T1's own insert does not block T1's own range query over the same key.
	r := apply(t, m, predlock.InsertEvent("T1", "IW1", 7))
	assertGranted(t, r, "IW1", "T1")
	r = apply(t, m, predlock.QueryEvent("T1", "QS", predlock.Range(1, false, 10, false)))
	assertGranted(t, r, "QS", "T1")
	// A second own insert on the same candidate key is also fine.
	r = apply(t, m, predlock.InsertEvent("T1", "IW2", 7))
	assertGranted(t, r, "IW2", "T1")

	// T2's range read covers T1's uncommitted written key -> it waits on the
	// write locks (not on T1's own query, which is read-compatible).
	r = apply(t, m, predlock.QueryEvent("T2", "QO", predlock.Range(1, false, 10, false)))
	w := assertWait(t, r, "T2", "QO", nil)
	if len(w.Blockers) != 2 {
		t.Fatalf("QO blockers = %+v, want the two T1 write locks", w.Blockers)
	}
	blockedOps := map[string]bool{}
	for _, b := range w.Blockers {
		if b.TxnID != "T1" || b.Kind != "insert" {
			t.Fatalf("unexpected blocker %+v", b)
		}
		blockedOps[b.RequestID] = true
	}
	if !blockedOps["IW1"] || !blockedOps["IW2"] {
		t.Fatalf("QO blocked by %v, want IW1 and IW2", blockedOps)
	}

	// T1 commit removes both writes (and its own query); T2's read wakes.
	r = apply(t, m, predlock.CommitEvent("T1"))
	assertGranted(t, r, "QO", "T2")
	assertProceeding(t, r, []string{"T2"})
	if len(r.Waiting) != 0 {
		t.Fatalf("QO should have woken, waiting=%+v", r.Waiting)
	}
	apply(t, m, predlock.CommitEvent("T2"))
}

// TestFIFOWriteWaiters verifies exact-key write-write blocking and FIFO
// wakeup: the first queued same-key insert gets the key, the next stays
// blocked by the newly granted write.
func TestFIFOWriteWaiters(t *testing.T) {
	m := predlock.NewManager()
	apply(t, m, predlock.BeginEvent("T1"))
	apply(t, m, predlock.BeginEvent("T2"))
	apply(t, m, predlock.BeginEvent("T3"))

	apply(t, m, predlock.InsertEvent("T1", "L", 5))
	r := apply(t, m, predlock.InsertEvent("T2", "W2", 5))
	assertWait(t, r, "T2", "W2", nil)
	w := findWait(t, r, "T2", "W2")
	if len(w.Blockers) != 1 || w.Blockers[0].RequestID != "L" {
		t.Fatalf("W2 blockers = %+v, want [L]", w.Blockers)
	}
	r = apply(t, m, predlock.InsertEvent("T3", "W3", 5))
	assertWait(t, r, "T3", "W3", nil)

	r = apply(t, m, predlock.CommitEvent("T1"))
	assertGranted(t, r, "W2", "T2")
	assertProceeding(t, r, []string{"T2"})
	assertWait(t, r, "T3", "W3", nil)
	w = findWait(t, r, "T3", "W3")
	if len(w.Blockers) != 1 || w.Blockers[0].RequestID != "W2" {
		t.Fatalf("W3 after L release blockers = %+v, want [W2] (remaining relation)", w.Blockers)
	}

	r = apply(t, m, predlock.CommitEvent("T2"))
	assertGranted(t, r, "W3", "T3")
	assertProceeding(t, r, []string{"T3"})
	if len(r.Waiting) != 0 {
		t.Fatalf("expected empty wait queue, got %+v", r.Waiting)
	}
	apply(t, m, predlock.CommitEvent("T3"))
}
