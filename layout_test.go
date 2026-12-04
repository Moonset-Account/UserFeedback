package predlock_test

import (
	"testing"

	"predlock"
)

// TestPhysicalTopologyChangesPreserveLogicalProtection is the storage-side
// clause: deleting a boundary key and splitting/merging leaf pages changes
// the physical gap map, but registered read predicates keep protecting their
// original logical ranges and insert decisions stay key-based.
func TestPhysicalTopologyChangesPreserveLogicalProtection(t *testing.T) {
	layout := predlock.NewLayout(
		predlock.LeafPage{ID: "p1", Keys: []predlock.Key{10, 20, 30}},
		predlock.LeafPage{ID: "p2", Keys: []predlock.Key{40, 50}},
	)
	m := predlock.NewManagerWithLayout(layout)

	initialGaps := gapIDs(m.Layout())
	if len(initialGaps) != 6 { // 5 keys -> 6 gaps
		t.Fatalf("initial gaps = %v, want 6", initialGaps)
	}
	if g, ok := findGap(m.Layout(), "gap(20,30)"); !ok || g.Page != "p1" {
		t.Fatalf("gap(20,30) initial owner = %+v ok=%v", g, ok)
	}

	for _, txn := range []string{"Tq", "Tw1", "Tw2", "Tw3"} {
		apply(t, m, predlock.BeginEvent(txn))
	}

	// Logical read constraint [18,32]: protects candidate keys 20, 25, 30, 32.
	r := apply(t, m, predlock.QueryEvent("Tq", "QLOG", predlock.Range(18, false, 32, false)))
	assertGranted(t, r, "QLOG", "Tq")

	r = apply(t, m, predlock.InsertEvent("Tw1", "I25a", 25))
	assertWait(t, r, "Tw1", "I25a", []string{"QLOG"})

	// --- Split p1 at threshold 25: [10,20] stays p1, [30] moves to p1r. ---
	r = apply(t, m, predlock.SplitLeafEvent("p1", 25, "p1r"))
	if r.LayoutChange == nil || r.LayoutChange.Kind != "split-leaf" {
		t.Fatalf("split result missing LayoutChange: %+v", r.LayoutChange)
	}
	if got := m.Layout(); len(got.Pages) != 3 || got.Pages[0].ID != "p1" || got.Pages[1].ID != "p1r" || got.Pages[2].ID != "p2" {
		t.Fatalf("pages after split = %+v", got.Pages)
	}
	if g, ok := findGap(m.Layout(), "gap(20,30)"); !ok || g.Page != "p1r" {
		t.Fatalf("after split gap(20,30) owner = %+v ok=%v, want p1r", g, ok)
	}
	if len(r.Granted) != 0 || len(r.Proceeding) != 0 {
		t.Fatalf("physical split must not grant lock requests: granted=%+v proceeding=%v", r.Granted, r.Proceeding)
	}
	assertWait(t, r, "Tw1", "I25a", []string{"QLOG"}) // protection unchanged

	// --- Merge p1 + p1r back into p1m. ---
	r = apply(t, m, predlock.MergeLeafEvent("p1", "p1r", "p1m"))
	if r.LayoutChange == nil || r.LayoutChange.Kind != "merge-leaf" {
		t.Fatalf("merge result missing LayoutChange: %+v", r.LayoutChange)
	}
	if got := m.Layout(); len(got.Pages) != 2 || got.Pages[0].ID != "p1m" || len(got.Pages[0].Keys) != 3 {
		t.Fatalf("pages after merge = %+v", got.Pages)
	}
	if g, ok := findGap(m.Layout(), "gap(20,30)"); !ok || g.Page != "p1m" {
		t.Fatalf("after merge gap(20,30) owner = %+v ok=%v, want p1m", g, ok)
	}
	assertWait(t, r, "Tw1", "I25a", []string{"QLOG"})

	// --- Delete boundary key 10: adjacent physical gaps merge. ---
	r = apply(t, m, predlock.PhysicalDeleteKeyEvent(10))
	if r.LayoutChange == nil || r.LayoutChange.Kind != "physical-delete-key" {
		t.Fatalf("delete result missing LayoutChange: %+v", r.LayoutChange)
	}
	afterDelete := m.Layout()
	if len(afterDelete.Gaps) != 5 { // 4 remaining keys -> 5 gaps
		t.Fatalf("gaps after deleting key 10 = %d (%v), want 5", len(afterDelete.Gaps), gapIDs(afterDelete))
	}
	if _, ok := findGap(afterDelete, "gap(-inf,20)"); !ok {
		t.Fatalf("expected merged gap gap(-inf,20), have %v", gapIDs(afterDelete))
	}
	if _, ok := findGap(afterDelete, "gap(-inf,10)"); ok {
		t.Fatal("old gap gap(-inf,10) should have disappeared")
	}
	if afterDelete.Version != 3 { // split + merge + delete
		t.Fatalf("layout version = %d, want 3", afterDelete.Version)
	}

	// New insertions after all topology churn are still judged by the ORIGINAL
	// logical predicate, not by the rebuilt physical gaps. Distinct candidate
	// keys are used so the query predicate (not same-key write serialization)
	// is the only blocker under test.
	r = apply(t, m, predlock.InsertEvent("Tw2", "I22", 22))
	assertWait(t, r, "Tw2", "I22", []string{"QLOG"})

	r = apply(t, m, predlock.InsertEvent("Tw3", "I32", 32)) // closed high endpoint
	assertWait(t, r, "Tw3", "I32", []string{"QLOG"})

	// A key outside the original logical range is still admitted even though
	// the physical gap map was rearranged.
	r = apply(t, m, predlock.InsertEvent("Tw2", "I15", 15)) // 15 < 18
	assertGranted(t, r, "I15", "Tw2")

	// Releasing the logical query wakes the original waiter and every later
	// one, in registration order despite the physical events in between.
	r = apply(t, m, predlock.CommitEvent("Tq"))
	gotOrder := make([]string, 0, len(r.Granted))
	for _, g := range r.Granted {
		gotOrder = append(gotOrder, g.RequestID)
	}
	wantOrder := []string{"I25a", "I22", "I32"}
	if len(gotOrder) != 3 {
		t.Fatalf("QLOG release granted %v, want %v", r.Granted, wantOrder)
	}
	for i, want := range wantOrder {
		if gotOrder[i] != want {
			t.Fatalf("wake order = %v, want %v", gotOrder, wantOrder)
		}
	}
	assertProceeding(t, r, []string{"Tw1", "Tw2", "Tw3"})
	if len(r.Waiting) != 0 {
		t.Fatalf("all QLOG waiters should wake, got %+v", r.Waiting)
	}
}

// TestLayoutChangeReportsBeforeAndAfter ensures topology events carry enough
// information for replay audit (affected gap ids are deterministic).
func TestLayoutChangeReportsBeforeAndAfter(t *testing.T) {
	m := predlock.NewManagerWithLayout(predlock.NewLayout(
		predlock.LeafPage{ID: "p", Keys: []predlock.Key{1, 2, 3, 4}},
	))
	apply(t, m, predlock.BeginEvent("T"))

	r := apply(t, m, predlock.SplitLeafEvent("p", 3, "pRight"))
	ch := r.LayoutChange
	if ch == nil {
		t.Fatal("nil layout change")
	}
	if len(ch.Before.Pages) != 1 || len(ch.After.Pages) != 2 {
		t.Fatalf("before pages=%d after pages=%d", len(ch.Before.Pages), len(ch.After.Pages))
	}
	if len(ch.AffectedGaps) == 0 {
		t.Fatal("split should report affected gaps")
	}
	// The gap at the split boundary changes owner.
	found := false
	for _, id := range ch.AffectedGaps {
		if id == "gap(2,3)" || id == "gap(3,4)" {
			found = true
		}
	}
	if !found {
		t.Fatalf("affected gaps %v do not include split-boundary gaps", ch.AffectedGaps)
	}

	// Splitting at a threshold that produces an empty side is rejected.
	err := applyErr(m, predlock.SplitLeafEvent("p", 1, "emptyLeft"))
	if err == nil {
		t.Fatal("split at min key (empty left side) should fail validation")
	}
	// Unknown layout key deletion is rejected and state is untouched.
	before := m.Layout()
	if err := applyErr(m, predlock.PhysicalDeleteKeyEvent(999)); err == nil {
		t.Fatal("delete absent key should fail")
	}
	after := m.Layout()
	if after.Version != before.Version {
		t.Fatal("failed physical event mutated layout version")
	}
	apply(t, m, predlock.CommitEvent("T"))
}
