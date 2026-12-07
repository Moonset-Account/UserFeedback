package idxscan_test

import (
	"testing"

	"idxscan"
)

// gapDataset builds four C1 prefixes. Prefix 10 contains a long gap of 2000
// entries whose C2 values can never match the query, so a correct skip scan
// must jump over them with a Seek instead of reading them one by one.
//
// Layout (values):
//
//	prefix NULL: 3 matching rows
//	prefix 10:   4 matching rows, 1 boundary row, 2000 gap rows
//	prefix 20:   4 matching rows, 1 boundary row
//	prefix 30:   4 matching rows
func gapDataset() (entries []idxscan.Entry, gapRowIDs map[int64]bool) {
	var id int64
	next := func() int64 { id++; return id }
	gapRowIDs = map[int64]bool{}

	add := func(c1 idxscan.Value, c2, c3 int64) {
		entries = append(entries, idxscan.Entry{
			Key: idxscan.Key{C1: c1, C2: idxscan.IntValue(c2), C3: idxscan.IntValue(c3), RowID: next()},
		})
	}

	// Prefix NULL: only matching rows.
	for i := int64(0); i < 3; i++ {
		add(idxscan.NullValue(), 5+i, 40)
	}

	// Prefix 10.
	for i := int64(0); i < 4; i++ {
		add(idxscan.IntValue(10), 2+i, 40+i) // C2 in [2,5]
	}
	add(idxscan.IntValue(10), 0, 40) // outside window, before it
	for g := int64(0); g < 2000; g++ {
		rid := next()
		gapRowIDs[rid] = true
		entries = append(entries, idxscan.Entry{
			Key: idxscan.Key{C1: idxscan.IntValue(10), C2: idxscan.IntValue(1000 + g), C3: idxscan.IntValue(1), RowID: rid},
		})
	}
	// A NULL C2 group inside the gap prefix (trailing under NULLS LAST).
	for i := 0; i < 3; i++ {
		entries = append(entries, idxscan.Entry{
			Key: idxscan.Key{C1: idxscan.IntValue(10), C2: idxscan.NullValue(), C3: idxscan.NullValue(), RowID: next()},
		})
	}

	// Prefix 20.
	for i := int64(0); i < 4; i++ {
		add(idxscan.IntValue(20), 2+i, 40)
	}
	add(idxscan.IntValue(20), 99, 1) // tail outside window

	// Prefix 30.
	for i := int64(0); i < 4; i++ {
		add(idxscan.IntValue(30), 5, 40+i)
	}

	return entries, gapRowIDs
}

func gapQuery() idxscan.Query {
	// Overlapping C2 ranges: [1,10] and [3,12] merge to [1,12]; C3 in [10,99].
	return idxscan.Query{
		C2Ranges: []idxscan.Range{
			{Start: 1, StartInclusive: true, End: intPtr(10), EndInclusive: true},
			{Start: 3, StartInclusive: true, End: intPtr(12), EndInclusive: true},
		},
		C3Ranges: []idxscan.Range{
			{Start: 10, StartInclusive: true, End: intPtr(99), EndInclusive: true},
		},
	}
}

func TestLongGapIsSkippedAndAudited(t *testing.T) {
	entries, gapRowIDs := gapDataset()
	if len(entries) != 2020 {
		t.Fatalf("synthetic dataset size = %d, want 2020", len(entries))
	}
	specs := ascSpecs()
	store, err := idxscan.NewMemStorage(specs, entries)
	if err != nil {
		t.Fatal(err)
	}
	q := gapQuery()

	sc, err := idxscan.NewScanner(store, specs, q)
	if err != nil {
		t.Fatal(err)
	}
	got, err := collect(sc)
	if err != nil {
		t.Fatalf("scan: %v", err)
	}
	want := bruteForce(entries, specs, q)
	if len(want) != 15 {
		t.Fatalf("baseline match count = %d, want 15", len(want))
	}
	assertIntSlices(t, got, want)

	log := store.AccessLog()

	// 1. At most the single gap row that first proves the window ended may be
	//    read; the remaining ~1999 rows of the long gap must be jumped over
	//    by boundary seeks.
	var readRows []int64
	gapReads := 0
	for _, ev := range log {
		if ev.Op == idxscan.OpRead && ev.RowID >= 0 {
			readRows = append(readRows, ev.RowID)
			if gapRowIDs[ev.RowID] {
				gapReads++
			}
		}
	}
	if gapReads > 1 {
		t.Fatalf("read %d rows of the 2000-row long gap, want at most 1 (the rest must be seek-skipped)", gapReads)
	}

	// 2. Total physical reads stay tiny relative to the 3322-entry index.
	if rc := store.ReadCount(); rc > 200 {
		t.Fatalf("ReadCount = %d, want <= 200 (index holds %d entries)", rc, len(entries))
	}

	// 3. The log must contain an exclusive Seek that leaves prefix 10 and
	//    lands directly in prefix 20 (the auditable skip over the gap tail).
	foundSkip := false
	for _, ev := range log {
		if ev.Op != idxscan.OpSeek || ev.Inclusive {
			continue
		}
		if ev.BoundaryKey != nil && ev.BoundaryKey.C1 == idxscan.IntValue(10) {
			// Landed entry (if any) must already belong to a later prefix.
			if ev.RowID >= 0 {
				if landed := rowEntry(entries, ev.RowID); landed.Key.C1 != idxscan.IntValue(10) {
					foundSkip = true
				}
			}
		}
	}
	if !foundSkip {
		t.Fatalf("no exclusive prefix-end seek from C1=10 found in access log: %+v", summarize(log))
	}
}

func TestLongGapWithDescendingAndNullsFirst(t *testing.T) {
	entries, gapRowIDs := gapDataset()
	q := gapQuery()
	specs := idxscan.SortSpecs{
		C1: idxscan.SortSpec{Dir: idxscan.Desc, NullsFirst: true},
		C2: idxscan.SortSpec{Dir: idxscan.Desc, NullsFirst: true},
		C3: idxscan.SortSpec{Dir: idxscan.Desc, NullsFirst: false},
	}
	store, err := idxscan.NewMemStorage(specs, entries)
	if err != nil {
		t.Fatal(err)
	}
	got, err := pagedCollect(store, specs, q, 4)
	if err != nil {
		t.Fatalf("paged scan: %v", err)
	}
	want := bruteForce(entries, specs, q)
	assertIntSlices(t, got, want)

	gapReads := 0
	for _, ev := range store.AccessLog() {
		if ev.Op == idxscan.OpRead && gapRowIDs[ev.RowID] {
			gapReads++
		}
	}
	if gapReads > 1 {
		t.Fatalf("read %d gap rows under descending ordering, want at most 1", gapReads)
	}
	if rc := store.ReadCount(); rc > 200 {
		t.Fatalf("desc ReadCount = %d, want <= 200", rc)
	}
}

func TestGapAllPrefixesEmptyStillFinishes(t *testing.T) {
	entries, _ := gapDataset()
	specs := ascSpecs()
	store, err := idxscan.NewMemStorage(specs, entries)
	if err != nil {
		t.Fatal(err)
	}
	// Window beyond every value: the operator must still walk prefixes via
	// seeks and terminate rather than stall.
	q := idxscan.Query{C2Ranges: []idxscan.Range{
		{Start: 5000, StartInclusive: true, End: intPtr(6000), EndInclusive: true},
	}}
	sc, err := idxscan.NewScanner(store, specs, q)
	if err != nil {
		t.Fatal(err)
	}
	got, cur, err := sc.NextPage(8)
	if err != nil {
		t.Fatalf("NextPage: %v", err)
	}
	if len(got) != 0 || cur.State != idxscan.StateFinished {
		t.Fatalf("got %v state %s, want empty/finished", got, cur.State)
	}
	// Only a handful of reads even though every prefix has long tails.
	if rc := store.ReadCount(); rc > 50 {
		t.Fatalf("ReadCount = %d, want <= 50", rc)
	}
}

func rowEntry(entries []idxscan.Entry, rowID int64) idxscan.Entry {
	for _, e := range entries {
		if e.Key.RowID == rowID {
			return e
		}
	}
	return idxscan.Entry{}
}

func summarize(log []idxscan.AccessEvent) []string {
	out := make([]string, 0, len(log))
	for _, ev := range log {
		out = append(out, string(ev.Op)+":"+itoa(int(ev.RowID)))
	}
	return out
}

func assertIntSlices(t *testing.T, got, want []int64) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("length mismatch: got %d want %d\ngot=%v\nwant=%v", len(got), len(want), got, want)
	}
	for i := range got {
		if got[i] != want[i] {
			t.Fatalf("pos %d: got %d want %d\ngot=%v\nwant=%v", i, got[i], want[i], got, want)
		}
	}
}
