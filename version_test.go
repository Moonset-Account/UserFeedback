package caplru_test

import (
	"fmt"
	"reflect"
	"sync"
	"testing"

	"caplru"
)

func smallDomain() caplru.Domain { return caplru.Domain{Lo: 1, Hi: 40} }

func canonicalBatch() caplru.Batch {
	return caplru.Batch{
		Events: []caplru.Event{
			{ID: "A1", Key: "A", Size: 3},
			{ID: "B1", Key: "B", Size: 7},
			{ID: "A2", Key: "A", Size: 3},
		},
	}
}

// TestLibraryCorrectionAndBranching is the end-to-end incremental/version
// campaign required by the statement: a batch is ingested, a later batch
// corrects an earlier size by stable ID, a branch is created from a saved
// version with an index-based correction plus new accesses, and every old
// version keeps answering point queries with results identical to an
// independent brute-force partition of its effective sequence.
func TestLibraryCorrectionAndBranching(t *testing.T) {
	lib, err := caplru.NewLibraryWithDomain(smallDomain())
	if err != nil {
		t.Fatal(err)
	}
	if lib.Domain() != smallDomain() {
		t.Fatalf("unexpected domain %+v", lib.Domain())
	}
	if lib.Head().ID() != 0 || lib.Root().ID() != 0 {
		t.Fatal("initial head/root must be version 0")
	}

	// Batch 1: the canonical example.
	v1, err := lib.Apply(canonicalBatch())
	if err != nil {
		t.Fatalf("Apply batch1: %v", err)
	}
	if v1.ID() != 1 || v1.ParentID() != 0 {
		t.Fatalf("v1 ids = %d parent %d", v1.ID(), v1.ParentID())
	}
	if lib.Head() != v1 {
		t.Fatal("Apply must advance the head")
	}

	// Old/current version point queries at the narrative capacities.
	checkQuery := func(v *caplru.Version, c int64, want caplru.Signature) {
		t.Helper()
		got, err := v.Query(c)
		if err != nil {
			t.Fatalf("v%d Query(%d): %v", v.ID(), c, err)
		}
		assertSignature(t, got, want)
	}
	checkQuery(v1, 6, caplru.Signature{Hits: 1, OriginBytes: 10, Order: []string{"A"}})
	checkQuery(v1, 7, caplru.Signature{Hits: 0, OriginBytes: 13, Order: []string{"A"}})
	checkQuery(v1, 10, caplru.Signature{Hits: 1, OriginBytes: 10, Order: []string{"B", "A"}})

	// Batch 2: correct the FIRST A access size 3 -> 8, targeting by ID.
	v2, err := lib.Apply(caplru.Batch{
		Corrections: []caplru.Correction{{ID: "A1", Size: 8}},
	})
	if err != nil {
		t.Fatalf("Apply correction batch: %v", err)
	}
	wantSeq2 := []caplru.Event{
		{ID: "A1", Key: "A", Size: 8},
		{ID: "B1", Key: "B", Size: 7},
		{ID: "A2", Key: "A", Size: 3},
	}
	if got := v2.Sequence(); !reflect.DeepEqual(got, wantSeq2) {
		t.Fatalf("v2 sequence mismatch:\n got=%#v\nwant=%#v", got, wantSeq2)
	}
	rep2, err := v2.Partition()
	if err != nil {
		t.Fatal(err)
	}
	if got := rep2.Intervals(); !reflect.DeepEqual(got, oracleRuns(wantSeq2, smallDomain())) {
		t.Fatalf("corrected v2 partition != brute force:\n got=%#v\nwant=%#v", got, oracleRuns(wantSeq2, smallDomain()))
	}

	// Branch from the SAVED v1 (not the current head v2): index correction
	// of event position 1 (B1: 7 -> 6) plus two new accesses. The head must
	// stay at v2; the branch is v3 with parent v1.
	v3, err := lib.ApplyFrom(v1, caplru.Batch{
		Events: []caplru.Event{
			{ID: "C1", Key: "C", Size: 4},
			{ID: "A3", Key: "A", Size: 2},
		},
		Corrections: []caplru.Correction{{Index: 1, Size: 6}},
	})
	if err != nil {
		t.Fatalf("ApplyFrom v1 branch: %v", err)
	}
	if v3.ParentID() != v1.ID() {
		t.Fatalf("v3 parent = %d, want %d", v3.ParentID(), v1.ID())
	}
	if lib.Head() != v2 {
		t.Fatal("ApplyFrom must not move the linear head")
	}
	wantSeq3 := []caplru.Event{
		{ID: "A1", Key: "A", Size: 3},
		{ID: "B1", Key: "B", Size: 6}, // index-corrected
		{ID: "A2", Key: "A", Size: 3},
		{ID: "C1", Key: "C", Size: 4},
		{ID: "A3", Key: "A", Size: 2},
	}
	if got := v3.Sequence(); !reflect.DeepEqual(got, wantSeq3) {
		t.Fatalf("v3 sequence mismatch:\n got=%#v\nwant=%#v", got, wantSeq3)
	}
	rep3, err := v3.Partition()
	if err != nil {
		t.Fatal(err)
	}
	if got := rep3.Intervals(); !reflect.DeepEqual(got, oracleRuns(wantSeq3, smallDomain())) {
		t.Fatalf("branched v3 partition != brute force:\n got=%#v\nwant=%#v", got, oracleRuns(wantSeq3, smallDomain()))
	}

	// The old v1 is immutable: its sequence still has A1=3 and its queries
	// are unchanged after v2 and v3 were created.
	if got := v1.Sequence(); !reflect.DeepEqual(got, canonicalBatch().Events) {
		t.Fatalf("v1 sequence was mutated by later versions: %#v", got)
	}
	checkQuery(v1, 6, caplru.Signature{Hits: 1, OriginBytes: 10, Order: []string{"A"}})
	checkQuery(v1, 7, caplru.Signature{Hits: 0, OriginBytes: 13, Order: []string{"A"}})
	checkQuery(v1, 10, caplru.Signature{Hits: 1, OriginBytes: 10, Order: []string{"B", "A"}})
	if rep1, err := v1.Partition(); err != nil {
		t.Fatal(err)
	} else if got := rep1.Intervals(); len(got) != 4 {
		t.Fatalf("v1 should still have its original 4 intervals over [1,40], got %d: %#v", len(got), got)
	}

	// The library registry retains every version and old versions answer
	// after yet another linear Apply from the current head v2.
	v4, err := lib.Apply(caplru.Batch{Events: []caplru.Event{{Key: "D", Size: 1}}})
	if err != nil {
		t.Fatal(err)
	}
	if v4.ParentID() != v2.ID() {
		t.Fatalf("v4 parent = %d want v2=%d", v4.ParentID(), v2.ID())
	}
	if lib.Head() != v4 {
		t.Fatal("head should advance to v4")
	}
	for _, id := range []int64{0, 1, 2, 3, 4} {
		if _, ok := lib.Version(id); !ok {
			t.Errorf("version %d not retained in registry", id)
		}
	}
	if _, ok := lib.Version(999); ok {
		t.Error("version 999 should not exist")
	}
	checkQuery(v2, 10, func() caplru.Signature {
		want, err := caplru.ReplayAt(wantSeq2, 10)
		if err != nil {
			t.Fatal(err)
		}
		return want.Signature
	}())
	checkQuery(v3, 12, func() caplru.Signature {
		want, err := caplru.ReplayAt(wantSeq3, 12)
		if err != nil {
			t.Fatal(err)
		}
		return want.Signature
	}())

	// Sequence() returns a defensive copy: mutating it must not corrupt v1.
	seq := v1.Sequence()
	seq[0].Size = 999999
	again := v1.Sequence()
	if again[0].Size != 3 {
		t.Fatalf("Version.Sequence() did not return a defensive copy: size now %d", again[0].Size)
	}
}

// TestLibraryAutoIDsAndNilParent checks library-assigned event IDs and
// ApplyFrom(nil) branching from the root.
func TestLibraryAutoIDsAndNilParent(t *testing.T) {
	lib := caplru.NewLibrary() // default 2^40 domain
	v, err := lib.Apply(caplru.Batch{Events: []caplru.Event{
		{Key: "A", Size: 1},
		{Key: "B", Size: 2},
	}})
	if err != nil {
		t.Fatal(err)
	}
	seq := v.Sequence()
	if seq[0].ID != "ev-1" || seq[1].ID != "ev-2" {
		t.Fatalf("auto IDs = %q, %q", seq[0].ID, seq[1].ID)
	}

	branch, err := lib.ApplyFrom(nil, caplru.Batch{Events: []caplru.Event{{Key: "C", Size: 3}}})
	if err != nil {
		t.Fatal(err)
	}
	if branch.ParentID() != 0 {
		t.Fatalf("branch from nil parent should root at 0, got %d", branch.ParentID())
	}
	if got := branch.Sequence(); len(got) != 1 || got[0].Key != "C" {
		t.Fatalf("root branch sequence wrong: %#v", got)
	}
	// The linear head is unaffected by the root branch.
	if lib.Head().ID() != v.ID() {
		t.Fatal("ApplyFrom(nil) must not change head")
	}
}

// TestLibraryValidationErrors covers the defensive error paths of the
// versioned API and point-query domain checks.
func TestLibraryValidationErrors(t *testing.T) {
	if _, err := caplru.NewLibraryWithDomain(caplru.Domain{Lo: 0, Hi: 10}); err == nil {
		t.Error("domain Lo=0 must be rejected")
	}
	if _, err := caplru.NewLibraryWithDomain(caplru.Domain{Lo: 10, Hi: 1}); err == nil {
		t.Error("reversed domain must be rejected")
	}
	if _, err := caplru.NewLibraryWithDomain(caplru.Domain{Lo: 1, Hi: caplru.MaxCapacity + 1}); err == nil {
		t.Error("domain Hi beyond 2^40 must be rejected")
	}

	lib := caplru.NewLibrary()
	v1, err := lib.Apply(caplru.Batch{Events: []caplru.Event{{ID: "x", Key: "A", Size: 3}}})
	if err != nil {
		t.Fatal(err)
	}

	badBatches := []caplru.Batch{
		{Events: []caplru.Event{{Key: "", Size: 1}}},
		{Events: []caplru.Event{{Key: "A", Size: -1}}},
		{Corrections: []caplru.Correction{{ID: "missing", Size: 1}}},
		{Corrections: []caplru.Correction{{Index: 5, Size: 1}}},
		{Corrections: []caplru.Correction{{Index: -1, Size: 1}}},
		{Corrections: []caplru.Correction{{ID: "x", Size: -2}}},
		{Events: []caplru.Event{{ID: "x", Key: "B", Size: 1}}}, // duplicate ID with v1
	}
	for i, b := range badBatches {
		if _, err := lib.ApplyFrom(v1, b); err == nil {
			t.Errorf("bad batch %d should fail validation: %#v", i, b)
		}
	}

	// The failed batches must not have created versions or changed v1.
	if len(v1.Sequence()) != 1 {
		t.Fatalf("v1 sequence changed after failed batches: %#v", v1.Sequence())
	}

	// Unknown parent is rejected.
	if _, err := lib.ApplyFrom(&caplru.Version{}, caplru.Batch{}); err == nil {
		t.Error("foreign/empty Version handle must be rejected as parent")
	}

	// Point queries outside the domain fail.
	if _, err := v1.Query(0); err == nil {
		t.Error("Query(0) must fail")
	}
	if _, err := v1.Query(caplru.MaxCapacity + 1); err == nil {
		t.Error("Query beyond 2^40 must fail")
	}
	if _, err := caplru.ReplayAt(nil, 0); err == nil {
		t.Error("ReplayAt(0) must fail")
	}
	if _, err := caplru.NewReplayer(caplru.MaxCapacity + 1); err == nil {
		t.Error("NewReplayer beyond domain must fail")
	}
	if _, err := caplru.Analyze([]caplru.Event{{Key: "A", Size: 1}}, caplru.Domain{Lo: 1, Hi: 2}); err != nil {
		t.Fatalf("valid Analyze should succeed: %v", err)
	}
	if _, err := caplru.Analyze([]caplru.Event{{Key: "", Size: 1}}, caplru.DefaultDomain()); err == nil {
		t.Error("Analyze with empty key must fail")
	}
}

// TestLibraryConcurrentBranches hammers the version registry and memoized
// partitions from multiple goroutines. Run with -race in CI/local checks.
func TestLibraryConcurrentBranches(t *testing.T) {
	lib, err := caplru.NewLibraryWithDomain(caplru.Domain{Lo: 1, Hi: 30})
	if err != nil {
		t.Fatal(err)
	}
	base, err := lib.Apply(caplru.Batch{Events: []caplru.Event{
		{Key: "A", Size: 3}, {Key: "B", Size: 7}, {Key: "A", Size: 3},
	}})
	if err != nil {
		t.Fatal(err)
	}

	const goroutines = 16
	var wg sync.WaitGroup
	errCh := make(chan error, goroutines)
	for g := 0; g < goroutines; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			batch := caplru.Batch{Events: []caplru.Event{{Key: "C", Size: int64(1 + g%12)}}}
			v, err := lib.ApplyFrom(base, batch)
			if err != nil {
				errCh <- err
				return
			}
			// Every branch and the shared base must answer point queries and
			// produce a partition without error.
			if _, err := v.Query(7); err != nil {
				errCh <- err
				return
			}
			if _, err := v.Partition(); err != nil {
				errCh <- err
				return
			}
			if _, err := base.Query(7); err != nil {
				errCh <- err
				return
			}
			if got := len(v.Sequence()); got != 4 {
				errCh <- fmt.Errorf("branch %d sequence len = %d", g, got)
			}
		}(g)
	}
	wg.Wait()
	close(errCh)
	for err := range errCh {
		t.Error(err)
	}

	// Base version still has exactly its original three events and four
	// intervals over [1,30] (the canonical partition boundaries 1/3/7/10
	// all lie inside the domain).
	if got := base.Sequence(); len(got) != 3 {
		t.Fatalf("base sequence len = %d, want 3", len(got))
	}
	rep, err := base.Partition()
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Intervals()) != 4 {
		t.Fatalf("base intervals = %d, want 4", len(rep.Intervals()))
	}
}
