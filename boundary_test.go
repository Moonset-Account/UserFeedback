package idxscan_test

import (
	"testing"

	"idxscan"
)

// TestMergeRangesOverlapAndAdjacency exercises the exported Range surface and
// verifies overlapping/adjacent/open ranges collapse to disjoint intervals
// without producing duplicate rows.
func TestMergeRangesOverlapAndAdjacency(t *testing.T) {
	q := idxscan.Query{
		C2Ranges: []idxscan.Range{
			{Start: 10, StartInclusive: true, End: intPtr(20), EndInclusive: true},
			{Start: 15, StartInclusive: true, End: intPtr(25), EndInclusive: true},    // overlaps
			{Start: 26, StartInclusive: true, End: intPtr(30), EndInclusive: true},    // adjacent -> merges
			{Start: 100, StartInclusive: false, End: intPtr(100), EndInclusive: true}, // empty
		},
	}
	store, err := idxscan.NewMemStorage(ascSpecs(), nil)
	if err != nil {
		t.Fatal(err)
	}
	sc, err := idxscan.NewScanner(store, ascSpecs(), q)
	if err != nil {
		t.Fatalf("NewScanner: %v", err)
	}
	// A scan over the merged [10,30] window must accept 10..30 once each.
	var entries []idxscan.Entry
	for v := int64(0); v <= 35; v++ {
		entries = append(entries, idxscan.Entry{
			Key: idxscan.Key{C1: idxscan.IntValue(1), C2: idxscan.IntValue(v), C3: idxscan.IntValue(0), RowID: v},
		})
	}
	st2, err := idxscan.NewMemStorage(ascSpecs(), entries)
	if err != nil {
		t.Fatal(err)
	}
	sc2, err := idxscan.NewScanner(st2, ascSpecs(), q)
	if err != nil {
		t.Fatal(err)
	}
	got, err := collect(sc2)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 21 { // 10..30 inclusive
		t.Fatalf("merged window matched %d rows, want 21 (10..30): %v", len(got), got)
	}
	_ = sc
}

// TestNormalizeOpenBounds checks open bounds shift by one integer.
func TestNormalizeOpenBounds(t *testing.T) {
	entries := []idxscan.Entry{
		{Key: idxscan.Key{C1: idxscan.IntValue(1), C2: idxscan.IntValue(5), C3: idxscan.IntValue(0), RowID: 1}},
		{Key: idxscan.Key{C1: idxscan.IntValue(1), C2: idxscan.IntValue(6), C3: idxscan.IntValue(0), RowID: 2}},
	}
	store, err := idxscan.NewMemStorage(ascSpecs(), entries)
	if err != nil {
		t.Fatal(err)
	}
	// 5 < C2 < 7 -> only C2 == 6.
	q := idxscan.Query{C2Ranges: []idxscan.Range{
		{Start: 5, StartInclusive: false, End: intPtr(7), EndInclusive: false},
	}}
	sc, err := idxscan.NewScanner(store, ascSpecs(), q)
	if err != nil {
		t.Fatal(err)
	}
	got, err := collect(sc)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 1 || got[0] != 2 {
		t.Fatalf("open bounds got %v, want [2]", got)
	}
}

// TestPhysicalExtrema covers the four direction/null combinations for both
// constrained and unconstrained boundary construction, indirectly through
// scans that must find rows at every physical edge.
func TestPhysicalExtremaAcrossOrderings(t *testing.T) {
	var entries []idxscan.Entry
	c2Vals := []idxscan.Value{idxscan.NullValue(), idxscan.IntValue(-100), idxscan.IntValue(5), idxscan.IntValue(100)}
	c3Vals := []idxscan.Value{idxscan.NullValue(), idxscan.IntValue(-100), idxscan.IntValue(5), idxscan.IntValue(100)}
	var id int64
	for _, c2 := range c2Vals {
		for _, c3 := range c3Vals {
			id++
			entries = append(entries, idxscan.Entry{
				Key: idxscan.Key{C1: idxscan.IntValue(1), C2: c2, C3: c3, RowID: id},
			})
		}
	}
	q := idxscan.Query{
		C2Ranges: []idxscan.Range{{Start: -1000, StartInclusive: true}},
		C3Ranges: []idxscan.Range{{Start: -1000, StartInclusive: true}},
	}
	for _, specs := range allSpecs() {
		specs := specs
		t.Run(specName(specs), func(t *testing.T) {
			store, err := idxscan.NewMemStorage(specs, entries)
			if err != nil {
				t.Fatal(err)
			}
			want := bruteForce(entries, specs, q)
			sc, err := idxscan.NewScanner(store, specs, q)
			if err != nil {
				t.Fatal(err)
			}
			got, err := collect(sc)
			if err != nil {
				t.Fatalf("scan: %v", err)
			}
			assertIntSlices(t, got, want)
		})
	}
}

// TestPrefixWithOnlyNullC2 confirms a prefix whose C2 is entirely NULL never
// matches but still terminates and moves to subsequent prefixes.
func TestPrefixWithOnlyNullC2(t *testing.T) {
	entries := []idxscan.Entry{
		{Key: idxscan.Key{C1: idxscan.IntValue(1), C2: idxscan.NullValue(), C3: idxscan.IntValue(5), RowID: 1}},
		{Key: idxscan.Key{C1: idxscan.IntValue(1), C2: idxscan.NullValue(), C3: idxscan.IntValue(6), RowID: 2}},
		{Key: idxscan.Key{C1: idxscan.IntValue(2), C2: idxscan.IntValue(5), C3: idxscan.IntValue(5), RowID: 3}},
	}
	q := idxscan.Query{C2Ranges: []idxscan.Range{
		{Start: 1, StartInclusive: true, End: intPtr(10), EndInclusive: true},
	}}
	for _, specs := range allSpecs() {
		specs := specs
		store, err := idxscan.NewMemStorage(specs, entries)
		if err != nil {
			t.Fatal(err)
		}
		want := bruteForce(entries, specs, q)
		sc, err := idxscan.NewScanner(store, specs, q)
		if err != nil {
			t.Fatal(err)
		}
		got, err := collect(sc)
		if err != nil {
			t.Fatalf("%s: %v", specName(specs), err)
		}
		assertIntSlices(t, got, want)
	}
}

// TestResumeAcrossFreshStorage proves reentrancy does not depend on in-memory
// cursor position: each page resumes against a brand new Store instance built
// from the same data.
func TestResumeAcrossFreshStorage(t *testing.T) {
	entries := buildExhaustiveData()
	specs := ascSpecs()
	q := overlappingQuery()
	want := bruteForce(entries, specs, q)

	store, err := idxscan.NewMemStorage(specs, entries)
	if err != nil {
		t.Fatal(err)
	}
	sc, err := idxscan.NewScanner(store, specs, q)
	if err != nil {
		t.Fatal(err)
	}
	var got []int64
	for {
		page, cur, err := sc.NextPage(4)
		if err != nil {
			t.Fatal(err)
		}
		got = append(got, page...)
		if cur.State == idxscan.StateFinished {
			break
		}
		data, err := idxscan.MarshalCursor(cur)
		if err != nil {
			t.Fatal(err)
		}
		parsed, err := idxscan.UnmarshalCursor(data)
		if err != nil {
			t.Fatal(err)
		}
		// Fresh storage each page: no shared cursor state can leak.
		freshStore, err := idxscan.NewMemStorage(specs, entries)
		if err != nil {
			t.Fatal(err)
		}
		sc, err = idxscan.Resume(freshStore, parsed)
		if err != nil {
			t.Fatalf("resume: %v", err)
		}
	}
	assertIntSlices(t, got, want)
}

// TestEmptyIndex confirms scans over an empty index finish cleanly.
func TestEmptyIndex(t *testing.T) {
	store, err := idxscan.NewMemStorage(ascSpecs(), nil)
	if err != nil {
		t.Fatal(err)
	}
	q := idxscan.Query{C2Ranges: []idxscan.Range{
		{Start: 1, StartInclusive: true, End: intPtr(10), EndInclusive: true},
	}}
	sc, err := idxscan.NewScanner(store, ascSpecs(), q)
	if err != nil {
		t.Fatal(err)
	}
	page, cur, err := sc.NextPage(10)
	if err != nil || len(page) != 0 || cur.State != idxscan.StateFinished {
		t.Fatalf("empty index: page=%v state=%s err=%v", page, cur.State, err)
	}
}
