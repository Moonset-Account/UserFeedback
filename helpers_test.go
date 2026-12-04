package predlock_test

import (
	"reflect"
	"sort"
	"testing"

	"predlock"
)

// apply applies e and fails the test on an unexpected error.
func apply(t *testing.T, m *predlock.Manager, e predlock.Event) predlock.StepResult {
	t.Helper()
	r, err := m.Apply(e)
	if err != nil {
		t.Fatalf("Apply(%s) unexpected error: %v", e.Kind, err)
	}
	return r
}

func applyErr(m *predlock.Manager, e predlock.Event) error {
	_, err := m.Apply(e)
	return err
}

func mustReplay(t *testing.T, events []predlock.Event) []predlock.StepResult {
	t.Helper()
	results, err := predlock.ReplayScript(events)
	if err != nil {
		t.Fatalf("ReplayScript unexpected error: %v", err)
	}
	return results
}

func findWait(t *testing.T, r predlock.StepResult, txn, op string) predlock.WaitInfo {
	t.Helper()
	for _, w := range r.Waiting {
		if w.TxnID == txn && w.RequestID == op {
			return w
		}
	}
	t.Fatalf("waiter txn=%s op=%s not found in step %d waiting %+v", txn, op, r.Step, r.Waiting)
	return predlock.WaitInfo{}
}

func assertWait(t *testing.T, r predlock.StepResult, txn, op string, wantQueries []string) predlock.WaitInfo {
	t.Helper()
	w := findWait(t, r, txn, op)
	got := w.BlockingQueryIDs()
	if got == nil {
		got = []string{}
	}
	if wantQueries == nil {
		wantQueries = []string{}
	}
	if !reflect.DeepEqual(got, wantQueries) {
		t.Fatalf("step %d waiter %s/%s blocking queries = %v, want %v (full blockers: %+v)",
			r.Step, txn, op, got, wantQueries, w.Blockers)
	}
	return w
}

func assertGranted(t *testing.T, r predlock.StepResult, opID, txn string) {
	t.Helper()
	for _, g := range r.Granted {
		if g.RequestID == opID && g.TxnID == txn {
			return
		}
	}
	t.Fatalf("step %d: expected grant of %s by %s, granted=%+v proceeding=%v",
		r.Step, opID, txn, r.Granted, r.Proceeding)
}

func assertProceeding(t *testing.T, r predlock.StepResult, want []string) {
	t.Helper()
	if !reflect.DeepEqual(r.Proceeding, want) {
		t.Fatalf("step %d proceeding = %v, want %v (granted=%+v)", r.Step, r.Proceeding, want, r.Granted)
	}
}

func assertStringSet(t *testing.T, got, want []string, label string) {
	t.Helper()
	g := append([]string(nil), got...)
	w := append([]string(nil), want...)
	sort.Strings(g)
	sort.Strings(w)
	if !reflect.DeepEqual(g, w) {
		t.Fatalf("%s = %v, want set %v", label, got, want)
	}
}

func gapIDs(l predlock.Layout) []string {
	out := make([]string, 0, len(l.Gaps))
	for _, g := range l.Gaps {
		out = append(out, g.ID)
	}
	sort.Strings(out)
	return out
}

func findGap(l predlock.Layout, id string) (predlock.Gap, bool) {
	for _, g := range l.Gaps {
		if g.ID == id {
			return g, true
		}
	}
	return predlock.Gap{}, false
}

// richScript exercises every event kind and the key interleavings; used for
// determinism / JSON replay checks.
func richScript() []predlock.Event {
	return []predlock.Event{
		predlock.BeginEvent("T1"),
		predlock.BeginEvent("T2"),
		predlock.BeginEvent("T3"),
		predlock.SavepointEvent("T1", "sp1"),
		predlock.QueryEvent("T1", "Q1", predlock.Range(10, true, 30, true)), // (10,30)
		predlock.SavepointEvent("T1", "sp2"),
		predlock.QueryEvent("T1", "Q2", predlock.Range(70, false, 100, true)), // [70,100)
		predlock.InsertEvent("T2", "I11", 11),
		predlock.InsertEvent("T3", "I70", 70),
		predlock.PhysicalDeleteKeyEvent(10),
		predlock.SplitLeafEvent("p1", 25, "p1r"),
		predlock.MergeLeafEvent("p1", "p1r", "p1m"),
		predlock.RollbackToSavepointEvent("T1", "sp2"),
		predlock.RollbackToSavepointEvent("T1", "sp1"),
		predlock.CommitEvent("T2"),
		predlock.CommitEvent("T3"),
		predlock.CommitEvent("T1"),
	}
}

func richLayout() predlock.Layout {
	return predlock.NewLayout(
		predlock.LeafPage{ID: "p1", Keys: []predlock.Key{10, 20, 30}},
		predlock.LeafPage{ID: "p2", Keys: []predlock.Key{40, 50, 70, 100}},
	)
}
