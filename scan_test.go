package idxscan_test

import (
	"reflect"
	"testing"

	"idxscan"
)

// buildExhaustiveData builds a deterministic dataset exercising nulls,
// repeated prefixes, tie groups (same C1/C2/C3, different RowID) and values
// both inside and outside the predicate windows.
func buildExhaustiveData() []idxscan.Entry {
	var entries []idxscan.Entry
	var id int64
	c1Vals := []idxscan.Value{
		idxscan.IntValue(1), idxscan.IntValue(2), idxscan.IntValue(3), idxscan.NullValue(),
	}
	c2Vals := []idxscan.Value{
		idxscan.NullValue(), idxscan.IntValue(0), idxscan.IntValue(2),
		idxscan.IntValue(5), idxscan.IntValue(8), idxscan.IntValue(12),
	}
	c3Vals := []idxscan.Value{
		idxscan.NullValue(), idxscan.IntValue(-3), idxscan.IntValue(1),
		idxscan.IntValue(4), idxscan.IntValue(7), idxscan.IntValue(100),
	}
	for _, c1 := range c1Vals {
		for _, c2 := range c2Vals {
			for _, c3 := range c3Vals {
				// Two rows per full key: a tie group that pagination may
				// split in the middle.
				for _, dup := range []int{0, 1} {
					id++
					entries = append(entries, idxscan.Entry{
						Key: idxscan.Key{
							C1:    c1,
							C2:    c2,
							C3:    c3,
							RowID: id*10 + int64(dup),
						},
					})
				}
			}
		}
	}
	return entries
}

func overlappingQuery() idxscan.Query {
	// C2: two ranges that overlap on [4,6] plus an open-bound range; after
	// merging they must not produce duplicate rows.
	return idxscan.Query{
		C2Ranges: []idxscan.Range{
			{Start: 2, StartInclusive: true, End: intPtr(6), EndInclusive: true},
			{Start: 4, StartInclusive: true, End: intPtr(9), EndInclusive: false},
			{Start: 12, StartInclusive: false, End: intPtr(20), EndInclusive: true}, // empty over data
		},
		C3Ranges: []idxscan.Range{
			{Start: 0, StartInclusive: false, End: intPtr(10), EndInclusive: true},
			{Start: 4, StartInclusive: true, End: intPtr(50), EndInclusive: true}, // overlaps
		},
	}
}

func TestScanMatchesBruteForceAllOrderings(t *testing.T) {
	entries := buildExhaustiveData()
	q := overlappingQuery()
	for _, specs := range allSpecs() {
		specs := specs
		t.Run(specName(specs), func(t *testing.T) {
			store, err := idxscan.NewMemStorage(specs, entries)
			if err != nil {
				t.Fatalf("NewMemStorage: %v", err)
			}
			want := bruteForce(entries, specs, q)

			sc, err := idxscan.NewScanner(store, specs, q)
			if err != nil {
				t.Fatalf("NewScanner: %v", err)
			}
			got, err := collect(sc)
			if err != nil {
				t.Fatalf("scan: %v", err)
			}
			if !reflect.DeepEqual(got, want) {
				t.Fatalf("scan result mismatch\n got=%v\nwant=%v", got, want)
			}
			if !ascendingUnique(got) {
				t.Fatalf("result not ordered/unique under physical order: %v", got)
			}
		})
	}
}

func TestScanPaginationAndJSONCursorAllOrderings(t *testing.T) {
	entries := buildExhaustiveData()
	q := overlappingQuery()
	pageSizes := []int{1, 2, 3, 5, 7, 13, 1000}
	for _, specs := range allSpecs() {
		specs := specs
		want := bruteForce(entries, specs, q)
		for _, ps := range pageSizes {
			ps := ps
			t.Run(specName(specs)+"/page"+itoa(ps), func(t *testing.T) {
				store, err := idxscan.NewMemStorage(specs, entries)
				if err != nil {
					t.Fatalf("NewMemStorage: %v", err)
				}
				got, err := pagedCollect(store, specs, q, ps)
				if err != nil {
					t.Fatalf("paged scan: %v", err)
				}
				if !reflect.DeepEqual(got, want) {
					t.Fatalf("paged mismatch (page=%d)\n got=%v\nwant=%v", ps, got, want)
				}
			})
		}
	}
}

func TestTieGroupSplitAcrossPages(t *testing.T) {
	// Dataset where many rows share C1/C2/C3 and only RowID differs.
	var entries []idxscan.Entry
	for r := int64(1); r <= 20; r++ {
		entries = append(entries, idxscan.Entry{
			Key: idxscan.Key{
				C1: idxscan.IntValue(7), C2: idxscan.IntValue(5),
				C3: idxscan.IntValue(5), RowID: 1000 + r,
			},
		})
	}
	// Add a second prefix to prove the prefix switch also preserves ties.
	for r := int64(1); r <= 5; r++ {
		entries = append(entries, idxscan.Entry{
			Key: idxscan.Key{
				C1: idxscan.IntValue(8), C2: idxscan.IntValue(5),
				C3: idxscan.IntValue(5), RowID: 2000 + r,
			},
		})
	}
	specs := ascSpecs()
	q := idxscan.Query{C2Ranges: []idxscan.Range{
		{Start: 5, StartInclusive: true, End: intPtr(5), EndInclusive: true},
	}}
	store, err := idxscan.NewMemStorage(specs, entries)
	if err != nil {
		t.Fatal(err)
	}
	got, err := pagedCollect(store, specs, q, 3) // splits every tie group
	if err != nil {
		t.Fatalf("paged: %v", err)
	}
	want := bruteForce(entries, specs, q)
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("tie split mismatch\n got=%v\nwant=%v", got, want)
	}
	if len(got) != 25 || !ascendingUnique(got) {
		t.Fatalf("tie group rows lost or duplicated: %v", got)
	}
}

func TestC3UnconstrainedAndOpenRanges(t *testing.T) {
	entries := buildExhaustiveData()
	q := idxscan.Query{
		C2Ranges: []idxscan.Range{
			{Start: 5, StartInclusive: false}, // C2 > 5, no upper bound
		},
	}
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
			t.Fatalf("scan: %v", err)
		}
		if !reflect.DeepEqual(got, want) {
			t.Fatalf("open range mismatch under %s\n got=%v\nwant=%v", specName(specs), got, want)
		}
	}
}

func TestEmptyResultAndValidation(t *testing.T) {
	entries := buildExhaustiveData()
	specs := ascSpecs()
	store, err := idxscan.NewMemStorage(specs, entries)
	if err != nil {
		t.Fatal(err)
	}
	q := idxscan.Query{C2Ranges: []idxscan.Range{
		{Start: 900, StartInclusive: true, End: intPtr(1000), EndInclusive: true},
	}}
	sc, err := idxscan.NewScanner(store, specs, q)
	if err != nil {
		t.Fatal(err)
	}
	got, cur, err := sc.NextPage(10)
	if err != nil {
		t.Fatalf("NextPage: %v", err)
	}
	if len(got) != 0 || cur.State != idxscan.StateFinished {
		t.Fatalf("empty result: got=%v state=%s", got, cur.State)
	}
	// Further pages on a finished scanner stay empty.
	again, cur2, err := sc.NextPage(10)
	if err != nil || len(again) != 0 || cur2.State != idxscan.StateFinished {
		t.Fatalf("finished scanner misbehaved: %v %s %v", again, cur2.State, err)
	}

	if _, err := idxscan.NewScanner(store, specs, idxscan.Query{}); err == nil {
		t.Fatal("expected error for query without C2 ranges")
	}
	if _, _, err := sc.NextPage(0); err == nil {
		t.Fatal("expected error for non-positive page limit")
	}
	bad := specs
	bad.C2.Dir = 0
	if _, err := idxscan.NewScanner(store, bad, q); err == nil {
		t.Fatal("expected error for invalid direction")
	}
}

func TestResumeFinishedCursor(t *testing.T) {
	entries := buildExhaustiveData()
	specs := ascSpecs()
	q := overlappingQuery()
	store, err := idxscan.NewMemStorage(specs, entries)
	if err != nil {
		t.Fatal(err)
	}
	sc, err := idxscan.NewScanner(store, specs, q)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := collect(sc); err != nil {
		t.Fatal(err)
	}
	cur := sc.Cursor()
	data, err := idxscan.MarshalCursor(cur)
	if err != nil {
		t.Fatal(err)
	}
	parsed, err := idxscan.UnmarshalCursor(data)
	if err != nil {
		t.Fatal(err)
	}
	resumed, err := idxscan.Resume(store, parsed)
	if err != nil {
		t.Fatalf("resume finished: %v", err)
	}
	page, outCur, err := resumed.NextPage(10)
	if err != nil || len(page) != 0 || outCur.State != idxscan.StateFinished {
		t.Fatalf("resumed finished scanner: page=%v state=%s err=%v", page, outCur.State, err)
	}
}

func ascendingUnique(ids []int64) bool {
	seen := make(map[int64]bool, len(ids))
	var prev int64
	first := true
	// Physical order is not numeric row-id order, so uniqueness is checked
	// against a set; callers compare ordering with the brute-force baseline.
	for _, id := range ids {
		if seen[id] {
			return false
		}
		seen[id] = true
		if !first && id == prev {
			return false
		}
		prev = id
		first = false
	}
	return true
}

func specName(s idxscan.SortSpecs) string {
	name := func(sp idxscan.SortSpec, col string) string {
		d := "asc"
		if sp.Dir == idxscan.Desc {
			d = "desc"
		}
		n := "nullsLast"
		if sp.NullsFirst {
			n = "nullsFirst"
		}
		return col + d + "/" + n
	}
	return name(s.C1, "c1") + "|" + name(s.C2, "c2") + "|" + name(s.C3, "c3")
}

func itoa(v int) string {
	if v == 0 {
		return "0"
	}
	neg := v < 0
	if neg {
		v = -v
	}
	var b []byte
	for v > 0 {
		b = append([]byte{byte('0' + v%10)}, b...)
		v /= 10
	}
	if neg {
		b = append([]byte{'-'}, b...)
	}
	return string(b)
}
