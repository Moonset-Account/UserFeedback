package bpred

import (
	"testing"
)

func newTest(t *testing.T, hb, tb uint) *Predictor {
	t.Helper()
	p, err := New(Config{HistoryBits: hb, TableBits: tb})
	if err != nil {
		t.Fatalf("New: %v", err)
	}
	return p
}

func TestIndexAliasingTwoAddresses(t *testing.T) {
	p := newTest(t, 4, 2)
	// 0x1000>>2 == 0x400 and 0x1010>>2 == 0x404; both have zero low two
	// bits, so the XOR with any history selects the same counter.
	for _, ghr := range []uint64{0, 1, 2, 3, 7, 15} {
		ia := p.Index(0x1000, ghr)
		ib := p.Index(0x1010, ghr)
		if ia != ib {
			t.Fatalf("ghr=%d: indexes differ: A=%d B=%d", ghr, ia, ib)
		}
	}
}

func TestFetchUsesIndexAndShiftsSpeculativeHistory(t *testing.T) {
	p := newTest(t, 3, 3)
	pred := p.Fetch(0x40)
	if pred.Seq != 0 {
		t.Fatalf("seq = %d, want 0", pred.Seq)
	}
	if want := p.Index(0x40, 0); pred.Index != want {
		t.Fatalf("index = %d, want %d", pred.Index, want)
	}
	if pred.CounterBefore != 2 || !pred.PredictedTaken {
		t.Fatalf("fresh counter: before=%d pred=%v, want 2/true", pred.CounterBefore, pred.PredictedTaken)
	}
	if p.GHR() != 1 {
		// predicted taken shifts a 1 into history
		t.Fatalf("ghr = %d, want 1", p.GHR())
	}
	p2 := p.Fetch(0x44)
	if p2.GHR != 1 {
		t.Fatalf("second fetch saw ghr=%d, want 1", p2.GHR)
	}
	// Two predicted-taken fetches -> history 0b11.
	if p.GHR() != 3 {
		t.Fatalf("after two fetches ghr=%d, want 3", p.GHR())
	}
}

func TestOutOfOrderResolutionAcceptedButCounterWaitsForCommit(t *testing.T) {
	p := newTest(t, 3, 2)
	a := p.Fetch(0x100) // idx computed, pred taken
	b := p.Fetch(0x108) // pred taken
	before := p.Table()

	// Resolve in reverse program order.
	if r := p.Resolve(b.Seq, false); r.Status != ReceiptAccepted {
		t.Fatalf("resolve b: %v", r.Status)
	}
	if r := p.Resolve(a.Seq, true); r.Status != ReceiptAccepted {
		t.Fatalf("resolve a: %v", r.Status)
	}
	if !equalTable(p.Table(), before) {
		t.Fatalf("counters changed before commit: %v -> %v", before, p.Table())
	}

	// A duplicate receipt is not a late receipt.
	if r := p.Resolve(b.Seq, false); r.Status != ReceiptDuplicate {
		t.Fatalf("duplicate resolve: %v", r.Status)
	}

	r := p.Commit(a.Seq)
	if r.Status != CommitCorrect {
		t.Fatalf("commit a: %v", r.Status)
	}
	if r.Index != a.Index || r.CounterAfter != 3 {
		t.Fatalf("commit a updated index %d to %d, want %d/3", r.Index, r.CounterAfter, a.Index)
	}
}

func TestCommitOutOfOrderRejected(t *testing.T) {
	p := newTest(t, 3, 2)
	a := p.Fetch(0x10)
	b := p.Fetch(0x18)
	p.Resolve(a.Seq, true)
	p.Resolve(b.Seq, true)

	if r := p.Commit(b.Seq); r.Status != CommitOutOfOrder {
		t.Fatalf("younger commit: %v, want out-of-order", r.Status)
	}
	if r := p.Commit(a.Seq); r.Status != CommitCorrect {
		t.Fatalf("oldest commit: %v", r.Status)
	}
	if r := p.Commit(b.Seq); r.Status != CommitCorrect {
		t.Fatalf("second commit: %v", r.Status)
	}
	if r := p.Commit(a.Seq); r.Status != CommitDuplicate {
		t.Fatalf("recommit: %v, want duplicate", r.Status)
	}
}

func TestCommitBeforeResolutionHeld(t *testing.T) {
	p := newTest(t, 4, 3)
	a := p.Fetch(0x200)
	if r := p.Commit(a.Seq); r.Status != CommitUnresolved {
		t.Fatalf("unresolved commit: %v", r.Status)
	}
	// Fetching more while the oldest is unresolved is allowed; head stays put.
	_ = p.Fetch(0x208)
	p.Resolve(a.Seq, true)
	if r := p.Commit(a.Seq); r.Status != CommitCorrect {
		t.Fatalf("commit after resolve: %v", r.Status)
	}
}

func TestCounterSaturatesBothDirections(t *testing.T) {
	if got := bump(2, true); got != 3 {
		t.Fatalf("2+taken = %d, want 3", got)
	}
	if got := bump(3, true); got != 3 {
		t.Fatalf("3+taken = %d, want 3", got)
	}
	if got := bump(1, false); got != 0 {
		t.Fatalf("1+not = %d, want 0", got)
	}
	if got := bump(0, false); got != 0 {
		t.Fatalf("0+not = %d, want 0", got)
	}
}

// TestNestedMispredictionAliasedCounter drives a trace in which two branch
// addresses (0x1000 and 0x1010) share the same counter for every history
// value. The first misprediction repairs history and squashes younger work;
// a fetch immediately after recovery lands on the under-corrected counter and
// produces a second, nested misprediction. Late receipts for squashed
// branches are recognized, and the final table state after the pipeline
// drains is checked.
func TestNestedMispredictionAliasedCounter(t *testing.T) {
	p := newTest(t, 2, 2) // ghr mask 0b11, 4 counters
	const addrA = 0x1000
	const addrB = 0x1010

	// Program order: A T, B N, A ?, B ?, then refetch after recovery.
	pred0 := p.Fetch(addrA)
	pred1 := p.Fetch(addrB)
	pred2 := p.Fetch(addrA)
	pred3 := p.Fetch(addrB)

	// Resolutions return out of order.
	mustReceipt(t, p.Resolve(pred3.Seq, true), ReceiptAccepted)
	mustReceipt(t, p.Resolve(pred1.Seq, false), ReceiptAccepted)
	mustReceipt(t, p.Resolve(pred0.Seq, true), ReceiptAccepted)

	// Commit 0: predicted taken, actual taken -> correct.
	r0 := p.Commit(pred0.Seq)
	if r0.Status != CommitCorrect || r0.Index != pred0.Index || r0.CounterAfter != 3 {
		t.Fatalf("commit0 = %+v, want correct at index %d counter 3", r0, pred0.Index)
	}
	if p.GHR() != pred3.GHR {
		t.Fatalf("correct commit changed ghr: %d", p.GHR())
	}

	// Commit 1: predicted taken, actual not taken -> misprediction.
	r1 := p.Commit(pred1.Seq)
	if r1.Status != CommitMisprediction {
		t.Fatalf("commit1 = %v, want misprediction", r1.Status)
	}
	if r1.Index != pred1.Index || r1.CounterAfter != 1 {
		t.Fatalf("commit1 index/counter = %d/%d, want %d/1", r1.Index, r1.CounterAfter, pred1.Index)
	}
	if r1.Squashed != 2 {
		t.Fatalf("commit1 squashed %d, want 2 (seq 2,3)", r1.Squashed)
	}
	// Repaired history: pred1 saw ghr=1; true outcome not-taken -> 1<<1|0.
	if want := uint64(2); p.GHR() != want {
		t.Fatalf("repaired ghr = %d, want %d", p.GHR(), want)
	}

	// Late receipts for the squashed branches are identified and discarded.
	mustReceipt(t, p.Resolve(pred2.Seq, true), ReceiptLateInvalidated)
	mustReceipt(t, p.Resolve(pred3.Seq, true), ReceiptLateInvalidated)
	lateTable := p.Table()

	// First fetch after recovery reuses the repaired history.
	rec := p.Fetch(addrA)
	if rec.GHR != 2 {
		t.Fatalf("first fetch after recovery saw ghr=%d, want 2", rec.GHR)
	}
	if rec.Index != p.Index(addrA, 2) {
		t.Fatalf("recovered fetch index = %d, want %d", rec.Index, p.Index(addrA, 2))
	}
	if rec.CounterBefore != 2 || !rec.PredictedTaken {
		t.Fatalf("recovered fetch read counter %d/%v, want 2/true", rec.CounterBefore, rec.PredictedTaken)
	}

	// It is aliased: B would have read the same counter at this history.
	if p.Index(addrB, 2) != rec.Index {
		t.Fatalf("alias broken at recovery: B index %d, A index %d", p.Index(addrB, 2), rec.Index)
	}

	// Nested misprediction: this recovered fetch predicted taken, actual not.
	p.Resolve(rec.Seq, false)
	r4 := p.Commit(rec.Seq)
	if r4.Status != CommitMisprediction {
		t.Fatalf("nested commit = %v, want misprediction", r4.Status)
	}
	if r4.Index != rec.Index || r4.CounterAfter != 1 {
		t.Fatalf("nested commit index/counter = %d/%d, want %d/1", r4.Index, r4.CounterAfter, rec.Index)
	}
	if want := uint64(0); p.GHR() != want {
		// recovered fetch saw ghr=2; true not-taken -> 2<<1|0 = 4, masked to 0.
		t.Fatalf("nested repaired ghr = %d, want %d", p.GHR(), want)
	}
	if equalTable(lateTable, p.Table()) {
		t.Fatalf("nested misprediction did not change table")
	}

	// Drain: no further fetches; the table is stable. Expected per-index
	// counters: idx0 3 (commit0 taken 2->3), idx1 1 (commit1 not-taken),
	// idx2 1 (nested commit not-taken), idx3 2 (untouched).
	want := []uint8{3, 1, 1, 2}
	if !equalTable(p.Table(), want) {
		t.Fatalf("final table = %v, want %v", p.Table(), want)
	}

	st := p.Stats()
	if st.Fetches != 5 {
		t.Fatalf("fetches = %d, want 5", st.Fetches)
	}
	if st.Commits != 3 {
		t.Fatalf("commits = %d, want 3", st.Commits)
	}
	if st.CorrectCommits != 1 {
		t.Fatalf("correct = %d, want 1", st.CorrectCommits)
	}
	if st.CommittedMispredictions != 2 {
		t.Fatalf("committed mispredictions = %d, want 2", st.CommittedMispredictions)
	}
	if st.SquashedBranches != 2 {
		t.Fatalf("squashed = %d, want 2", st.SquashedBranches)
	}
	if st.LateReceipts != 2 {
		t.Fatalf("late receipts = %d, want 2", st.LateReceipts)
	}
}

func TestLatentCommitForSquashedBranchIgnored(t *testing.T) {
	p := newTest(t, 2, 2)
	a := p.Fetch(0x2000)
	b := p.Fetch(0x2010)
	p.Resolve(a.Seq, false) // predicted taken (fresh counter 2) -> later mispredicted
	p.Resolve(b.Seq, true)
	_ = p.Commit(a.Seq) // misprediction, squashes b
	if r := p.Commit(b.Seq); r.Status != CommitIgnoredInvalidated {
		t.Fatalf("commit of squashed branch = %v, want ignored-invalidated", r.Status)
	}
}

func mustReceipt(t *testing.T, r Receipt, want ReceiptStatus) {
	t.Helper()
	if r.Status != want {
		t.Fatalf("receipt seq %d = %v, want %v", r.Seq, r.Status, want)
	}
}

func equalTable(a, b []uint8) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}
