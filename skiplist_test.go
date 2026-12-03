package skiplist_test

import (
	"errors"
	"fmt"
	"math/rand"
	"reflect"
	"strings"
	"testing"

	"skiplist"
)

func cmpString(a, b string) int { return strings.Compare(a, b) }

// refTowerEdges computes the expected tower edges for a sorted want slice
// (ordered by (Key, RowID)) and 1-based layer.
func refTowerEdges(want []skiplist.Row[string], level int) []skiplist.TowerEdge {
	edges := make([]skiplist.TowerEdge, 0)
	prevRank := 0
	var prevID int64
	for i, r := range want {
		if r.Level >= level {
			rank := i + 1
			edges = append(edges, skiplist.TowerEdge{
				FromRowID: prevID,
				ToRowID:   r.RowID,
				Span:      rank - prevRank,
			})
			prevRank = rank
			prevID = r.RowID
		}
	}
	return edges
}

func refRowIDs(want []skiplist.Row[string], level int) []int64 {
	ids := make([]int64, 0)
	for _, r := range want {
		if r.Level >= level {
			ids = append(ids, r.RowID)
		}
	}
	return ids
}

// assertStructure checks bottom order, layer-1 spans, and every layer's
// exact edge/row sequence against the reference model. It accepts any
// Reader (mutable List or immutable Snapshot).
func assertStructure(t *testing.T, r skiplist.Reader[string], want []skiplist.Row[string], maxLevel int) {
	t.Helper()
	if r.Len() != len(want) {
		t.Fatalf("Len() = %d, want %d", r.Len(), len(want))
	}

	bottomIDs, err := r.TowerRowIDs(1)
	if err != nil {
		t.Fatalf("TowerRowIDs(1): %v", err)
	}
	if len(bottomIDs) != len(want) {
		t.Fatalf("bottom row count = %d, want %d", len(bottomIDs), len(want))
	}
	for i, w := range want {
		if bottomIDs[i] != w.RowID {
			t.Fatalf("bottom order[%d] = row %d, want row %d (key %q)",
				i, bottomIDs[i], w.RowID, w.Key)
		}
	}

	edges1, err := r.TowerEdges(1)
	if err != nil {
		t.Fatalf("TowerEdges(1): %v", err)
	}
	for _, e := range edges1 {
		if e.Span != 1 {
			t.Fatalf("layer-1 edge %d->%d has span %d, want 1", e.FromRowID, e.ToRowID, e.Span)
		}
	}

	for lv := 1; lv <= maxLevel; lv++ {
		gotEdges, err := r.TowerEdges(lv)
		if err != nil {
			t.Fatalf("TowerEdges(%d): %v", lv, err)
		}
		wantEdges := refTowerEdges(want, lv)
		if !reflect.DeepEqual(gotEdges, wantEdges) {
			t.Fatalf("layer %d edges mismatch:\n got=%v\nwant=%v", lv, gotEdges, wantEdges)
		}

		gotIDs, err := r.TowerRowIDs(lv)
		if err != nil {
			t.Fatalf("TowerRowIDs(%d): %v", lv, err)
		}
		wantIDs := refRowIDs(want, lv)
		if !reflect.DeepEqual(gotIDs, wantIDs) {
			t.Fatalf("layer %d row ids = %v, want %v", lv, gotIDs, wantIDs)
		}

		gotRows, err := r.LevelRows(lv)
		if err != nil {
			t.Fatalf("LevelRows(%d): %v", lv, err)
		}
		wantRows := make([]skiplist.Row[string], 0, len(wantIDs))
		for _, w := range want {
			if w.Level >= lv {
				wantRows = append(wantRows, w)
			}
		}
		if !reflect.DeepEqual(gotRows, wantRows) {
			t.Fatalf("layer %d rows mismatch:\n got=%v\nwant=%v", lv, gotRows, wantRows)
		}
	}
}

// assertAllRanks checks GetByRank and RankOfRow for every expected row.
func assertAllRanks(t *testing.T, l skiplist.Reader[string], want []skiplist.Row[string]) {
	t.Helper()
	for i, w := range want {
		got, ok := l.GetByRank(i + 1)
		if !ok {
			t.Fatalf("GetByRank(%d) not found", i+1)
		}
		if got != w {
			t.Fatalf("GetByRank(%d) = %+v, want %+v", i+1, got, w)
		}
		r, ok := l.RankOfRow(w.RowID)
		if !ok {
			t.Fatalf("RankOfRow(%d) not found", w.RowID)
		}
		if r != i+1 {
			t.Fatalf("RankOfRow(%d) = %d, want %d", w.RowID, r, i+1)
		}
	}
	if _, ok := l.GetByRank(0); ok {
		t.Fatal("GetByRank(0) should fail")
	}
	if _, ok := l.GetByRank(len(want) + 1); ok {
		t.Fatalf("GetByRank(%d) should fail", len(want)+1)
	}
	if _, ok := l.RankOfRow(999999); ok {
		t.Fatal("RankOfRow for unknown id should fail")
	}
}

// dataset20 returns 20 rows: four rows per key block (keys k00..k04),
// unique row ids 1..20, fixed levels 1..5 cycling. The sorted order is
// exactly row id order.
func dataset20() []skiplist.Row[string] {
	rows := make([]skiplist.Row[string], 20)
	for i := 0; i < 20; i++ {
		rows[i] = skiplist.Row[string]{
			Key:   fmt.Sprintf("k%02d", i/4),
			RowID: int64(i + 1),
			Level: 1 + (i % 5),
		}
	}
	return rows
}

func buildList(t *testing.T, rows []skiplist.Row[string], maxLevel int, reverse bool) *skiplist.List[string] {
	t.Helper()
	l := skiplist.New[string](cmpString, skiplist.WithMaxLevel[string](maxLevel))
	if reverse {
		for i := len(rows) - 1; i >= 0; i-- {
			if err := l.Insert(rows[i]); err != nil {
				t.Fatalf("insert row %d: %v", rows[i].RowID, err)
			}
		}
	} else {
		for _, r := range rows {
			if err := l.Insert(r); err != nil {
				t.Fatalf("insert row %d: %v", r.RowID, err)
			}
		}
	}
	return l
}

func TestHandExampleTowerSpans(t *testing.T) {
	const maxLevel = 4
	// The worked example from the design notes; inserted out of order.
	rows := []skiplist.Row[string]{
		{Key: "a", RowID: 1, Level: 1},
		{Key: "a", RowID: 2, Level: 3},
		{Key: "b", RowID: 3, Level: 1},
		{Key: "c", RowID: 4, Level: 2},
	}
	l := buildList(t, []skiplist.Row[string]{rows[2], rows[0], rows[3], rows[1]}, maxLevel, false)

	want := rows // already in (Key, RowID) order
	assertStructure(t, l, want, maxLevel)
	assertAllRanks(t, l, want)

	// Exact edge assertions for every layer.
	checkEdges := func(level int, wantEdges []skiplist.TowerEdge) {
		t.Helper()
		got, err := l.TowerEdges(level)
		if err != nil {
			t.Fatalf("TowerEdges(%d): %v", level, err)
		}
		if !reflect.DeepEqual(got, wantEdges) {
			t.Fatalf("layer %d: got %v want %v", level, got, wantEdges)
		}
	}
	checkEdges(1, []skiplist.TowerEdge{
		{FromRowID: 0, ToRowID: 1, Span: 1},
		{FromRowID: 1, ToRowID: 2, Span: 1},
		{FromRowID: 2, ToRowID: 3, Span: 1},
		{FromRowID: 3, ToRowID: 4, Span: 1},
	})
	checkEdges(2, []skiplist.TowerEdge{
		{FromRowID: 0, ToRowID: 2, Span: 2}, // head -> v2 skips v1
		{FromRowID: 2, ToRowID: 4, Span: 2}, // v2 -> v4 skips v3
	})
	checkEdges(3, []skiplist.TowerEdge{
		{FromRowID: 0, ToRowID: 2, Span: 2},
	})
	checkEdges(4, []skiplist.TowerEdge{}) // no row reaches layer 4

	if got := l.RowsByKey("a"); !reflect.DeepEqual(got, want[:2]) {
		t.Fatalf("RowsByKey(a) = %+v", got)
	}
	if got := l.RangeKeys("a", "b"); !reflect.DeepEqual(got, want[:3]) {
		t.Fatalf("RangeKeys(a,b) = %+v", got)
	}
	if got := l.RangeKeys("b", "c"); !reflect.DeepEqual(got, want[2:]) {
		t.Fatalf("RangeKeys(b,c) = %+v", got)
	}
	if got := l.RangeKeys("d", "z"); len(got) != 0 {
		t.Fatalf("RangeKeys(d,z) = %+v, want empty", got)
	}
	if got := l.RangeKeys("c", "a"); len(got) != 0 {
		t.Fatalf("inverted range should be empty, got %+v", got)
	}

	// Argument validation.
	if _, err := l.TowerEdges(0); !errors.Is(err, skiplist.ErrInvalidLevel) {
		t.Fatalf("TowerEdges(0) err = %v, want ErrInvalidLevel", err)
	}
	if _, err := l.TowerEdges(5); !errors.Is(err, skiplist.ErrInvalidLevel) {
		t.Fatalf("TowerEdges(5) err = %v, want ErrInvalidLevel", err)
	}
	if err := l.Insert(skiplist.Row[string]{Key: "x", RowID: 5, Level: 0}); !errors.Is(err, skiplist.ErrInvalidLevel) {
		t.Fatalf("level 0 insert err = %v", err)
	}
	if err := l.Insert(skiplist.Row[string]{Key: "x", RowID: 5, Level: 5}); !errors.Is(err, skiplist.ErrInvalidLevel) {
		t.Fatalf("level 5 insert err = %v", err)
	}
	if err := l.Insert(skiplist.Row[string]{Key: "dup", RowID: 1, Level: 1}); !errors.Is(err, skiplist.ErrDuplicateRow) {
		t.Fatalf("duplicate row id err = %v", err)
	}
	// Failed inserts must not change the list.
	if l.Len() != 4 {
		t.Fatalf("Len after failed inserts = %d, want 4", l.Len())
	}
}

func TestSplitAtTableBoundariesAndEqualRuns(t *testing.T) {
	rows := dataset20()
	const maxLevel = 8
	// Cuts include empty sides, exact group boundaries and interior points
	// inside equal-key runs (r=3 inside k00 rows 1..4; r=7 inside k01).
	cuts := []int{0, 1, 3, 4, 5, 7, 8, 10, 19, 20}

	for _, r := range cuts {
		t.Run(fmt.Sprintf("cut-%d", r), func(t *testing.T) {
			l := buildList(t, rows, maxLevel, true) // reverse insertion order
			left, right, err := l.SplitAt(r)
			if err != nil {
				t.Fatalf("SplitAt(%d): %v", r, err)
			}
			if left == nil || right == nil {
				t.Fatal("SplitAt returned nil side")
			}
			assertStructure(t, left, rows[:r], maxLevel)
			assertStructure(t, right, rows[r:], maxLevel)
			assertAllRanks(t, left, rows[:r])
			assertAllRanks(t, right, rows[r:])

			// The receiver is reset to an empty, usable list.
			if l.Len() != 0 {
				t.Fatalf("receiver Len after split = %d, want 0", l.Len())
			}
			if err := l.Insert(skiplist.Row[string]{Key: "zzz", RowID: 999, Level: 2}); err != nil {
				t.Fatalf("insert into reset receiver: %v", err)
			}
			if got, ok := l.GetByRank(1); !ok || got.RowID != 999 {
				t.Fatalf("reset receiver unusable: GetByRank(1)=%+v,%v", got, ok)
			}
		})
	}

	// Out-of-range split must fail atomically and leave the list readable.
	l := buildList(t, rows, maxLevel, false)
	for _, bad := range []int{-1, 21, 100} {
		left, right, err := l.SplitAt(bad)
		if !errors.Is(err, skiplist.ErrInvalidRank) {
			t.Fatalf("SplitAt(%d) err = %v, want ErrInvalidRank", bad, err)
		}
		if left != nil || right != nil {
			t.Fatalf("SplitAt(%d) returned non-nil sides on error", bad)
		}
		if l.Len() != 20 {
			t.Fatalf("Len after failed SplitAt(%d) = %d, want 20", bad, l.Len())
		}
		got, ok := l.GetByRank(20)
		if !ok || got.RowID != 20 {
			t.Fatalf("list not readable after failed split: %+v,%v", got, ok)
		}
	}
}

func TestSplitLandsInsideLongEqualKeyRun(t *testing.T) {
	const maxLevel = 6
	// Eight rows share the identical key "same"; neighbours bracket the run
	// with keys that sort strictly before and after it.
	rows := []skiplist.Row[string]{
		{Key: "a-before", RowID: 1, Level: 2},
	}
	for id := int64(2); id <= 9; id++ {
		rows = append(rows, skiplist.Row[string]{Key: "same", RowID: id, Level: 1 + int(id%4)})
	}
	rows = append(rows, skiplist.Row[string]{Key: "z-after", RowID: 10, Level: 3})

	l := buildList(t, rows, maxLevel, true)
	r := 4 // ranks: 1 before; 2..9 the equal run; cut after rank 4 -> inside run
	left, right, err := l.SplitAt(r)
	if err != nil {
		t.Fatal(err)
	}
	if got := left.RowsByKey("same"); len(got) != 3 || got[0].RowID != 2 || got[2].RowID != 4 {
		t.Fatalf("left equal-run rows = %+v, want ids 2,3,4", got)
	}
	if got := right.RowsByKey("same"); len(got) != 5 || got[0].RowID != 5 || got[4].RowID != 9 {
		t.Fatalf("right equal-run rows = %+v, want ids 5..9", got)
	}
	assertStructure(t, left, rows[:r], maxLevel)
	assertStructure(t, right, rows[r:], maxLevel)

	// Rejoin at the same boundary: the full index is restored exactly.
	if err := left.Merge(right); err != nil {
		t.Fatalf("Merge after inside-run split: %v", err)
	}
	assertStructure(t, left, rows, maxLevel)
	assertAllRanks(t, left, rows)
	if right.Len() != 0 {
		t.Fatalf("consumed right Len = %d, want 0", right.Len())
	}
}

func TestMergeCompatibleFailureAndReadability(t *testing.T) {
	const maxLevel = 6

	// Independent but boundary-compatible lists.
	aRows := []skiplist.Row[string]{
		{Key: "apple", RowID: 1, Level: 2},
		{Key: "banana", RowID: 2, Level: 1},
	}
	bRows := []skiplist.Row[string]{
		{Key: "cherry", RowID: 3, Level: 1},
		{Key: "date", RowID: 4, Level: 3},
	}
	a := buildList(t, aRows, maxLevel, false)
	b := buildList(t, bRows, maxLevel, false)
	if err := a.Merge(b); err != nil {
		t.Fatalf("compatible Merge: %v", err)
	}
	want := append(append([]skiplist.Row[string]{}, aRows...), bRows...)
	assertStructure(t, a, want, maxLevel)
	assertAllRanks(t, a, want)
	if b.Len() != 0 {
		t.Fatalf("argument b Len after success = %d, want 0", b.Len())
	}

	// Incompatible boundaries: merge must fail and leave both sides intact.
	x := buildList(t, []skiplist.Row[string]{{Key: "zebra", RowID: 10, Level: 1}}, maxLevel, false)
	y := buildList(t, []skiplist.Row[string]{{Key: "alpha", RowID: 11, Level: 1}}, maxLevel, false)
	xEdgesBefore, _ := x.TowerEdges(1)
	yEdgesBefore, _ := y.TowerEdges(1)
	if err := x.Merge(y); !errors.Is(err, skiplist.ErrBoundary) {
		t.Fatalf("incompatible Merge err = %v, want ErrBoundary", err)
	}
	if x.Len() != 1 || y.Len() != 1 {
		t.Fatalf("lengths after failed merge: x=%d y=%d, want 1/1", x.Len(), y.Len())
	}
	if got, ok := x.GetByRank(1); !ok || got.Key != "zebra" {
		t.Fatalf("x not readable after failed merge: %+v,%v", got, ok)
	}
	if got, ok := y.GetByRank(1); !ok || got.Key != "alpha" {
		t.Fatalf("y not readable after failed merge: %+v,%v", got, ok)
	}
	if got, ok := x.RankOfRow(10); !ok || got != 1 {
		t.Fatalf("x RankOfRow after failure = %d,%v", got, ok)
	}
	if got, ok := y.RankOfRow(11); !ok || got != 1 {
		t.Fatalf("y RankOfRow after failure = %d,%v", got, ok)
	}
	xEdgesAfter, _ := x.TowerEdges(1)
	yEdgesAfter, _ := y.TowerEdges(1)
	if !reflect.DeepEqual(xEdgesBefore, xEdgesAfter) || !reflect.DeepEqual(yEdgesBefore, yEdgesAfter) {
		t.Fatal("tower edges changed after failed merge")
	}
	// Both sides remain structurally usable: split and insert still work.
	xl, xr, err := x.SplitAt(0)
	if err != nil || xl.Len() != 0 || xr.Len() != 1 {
		t.Fatalf("x.SplitAt(0) after failed merge: xl=%d xr=%d err=%v", xl.Len(), xr.Len(), err)
	}
	if err := y.Insert(skiplist.Row[string]{Key: "beta", RowID: 12, Level: 2}); err != nil {
		t.Fatalf("insert into y after failed merge: %v", err)
	}
	if y.Len() != 2 {
		t.Fatalf("y Len after insert = %d, want 2", y.Len())
	}

	// Shared row id across compatible boundaries is rejected atomically.
	p := buildList(t, []skiplist.Row[string]{{Key: "a", RowID: 1, Level: 1}}, maxLevel, false)
	q := buildList(t, []skiplist.Row[string]{{Key: "b", RowID: 1, Level: 1}}, maxLevel, false)
	if err := p.Merge(q); !errors.Is(err, skiplist.ErrDuplicateRow) {
		t.Fatalf("duplicate-id Merge err = %v, want ErrDuplicateRow", err)
	}
	if p.Len() != 1 || q.Len() != 1 {
		t.Fatal("lists mutated by duplicate-id failed merge")
	}

	// Self merge is rejected.
	if err := p.Merge(p); !errors.Is(err, skiplist.ErrSameList) {
		t.Fatalf("self Merge err = %v, want ErrSameList", err)
	}
	if p.Len() != 1 {
		t.Fatalf("p Len after self-merge attempt = %d", p.Len())
	}

	// Merging into an empty receiver adopts the other list wholesale.
	empty := skiplist.New[string](cmpString, skiplist.WithMaxLevel[string](maxLevel))
	full := buildList(t, dataset20(), maxLevel, false)
	if err := empty.Merge(full); err != nil {
		t.Fatalf("empty.Merge(full): %v", err)
	}
	assertStructure(t, empty, dataset20(), maxLevel)
	if full.Len() != 0 {
		t.Fatalf("argument full Len after adoption = %d, want 0", full.Len())
	}
}

func TestSnapshotUnaffectedBySplitMergeAndMutations(t *testing.T) {
	const maxLevel = 6
	rows := dataset20()[:12] // keys k00..k02 with four rows each
	l := buildList(t, rows, maxLevel, false)

	snap := l.Snapshot()
	if snap.Len() != len(rows) {
		t.Fatalf("snapshot Len = %d", snap.Len())
	}
	assertStructure(t, snap, rows, maxLevel)
	assertAllRanks(t, snap, rows)
	snapEdgesBefore, _ := snap.TowerEdges(3)

	// Defensive copy of Rows() cannot corrupt the snapshot.
	returned := snap.Rows()
	returned[0].Key = "MUTATED"
	if snap.Rows()[0].Key == "MUTATED" {
		t.Fatal("Snapshot.Rows() aliases internal storage")
	}

	// Split the live list in the middle of the k01 equal-key run.
	a, b, err := l.SplitAt(6) // ranks 1..4 k00, 5..8 k01 -> cut after rank 6
	if err != nil {
		t.Fatal(err)
	}
	// Diverge the live halves so content, not just structure, changes.
	if err := a.Insert(skiplist.Row[string]{Key: "zzz-new", RowID: 100, Level: 2}); err != nil {
		t.Fatal(err)
	}
	if err := b.Insert(skiplist.Row[string]{Key: "aaa-new", RowID: 101, Level: 1}); err != nil {
		t.Fatal(err)
	}
	// Boundaries are now incompatible on purpose; merge must fail.
	if err := a.Merge(b); !errors.Is(err, skiplist.ErrBoundary) {
		t.Fatalf("diverged Merge err = %v, want ErrBoundary", err)
	}

	// The original snapshot is still the exact pre-split point in time.
	if snap.Len() != 12 {
		t.Fatalf("snapshot Len changed to %d", snap.Len())
	}
	assertAllRanks(t, snap, rows)
	snapEdgesAfter, _ := snap.TowerEdges(3)
	if !reflect.DeepEqual(snapEdgesBefore, snapEdgesAfter) {
		t.Fatal("snapshot tower edges changed after live split/merge/insert")
	}
	if _, ok := snap.RankOfRow(100); ok {
		t.Fatal("snapshot must not contain rows inserted after it was taken")
	}
	if got := snap.RowsByKey("k01"); len(got) != 4 {
		t.Fatalf("snapshot RowsByKey(k01) = %d rows, want 4", len(got))
	}
	if got, ok := snap.GetByRank(12); !ok || got.RowID != 12 {
		t.Fatalf("snapshot last rank = %+v,%v", got, ok)
	}

	// A fresh snapshot of the mutated half sees the new state.
	snapA := a.Snapshot()
	if snapA.Len() != 7 {
		t.Fatalf("snapA Len = %d, want 7 (6 split rows + 1 insert)", snapA.Len())
	}
	if _, ok := snapA.RankOfRow(100); !ok {
		t.Fatal("new snapshot of mutated half missing inserted row")
	}

	// Empty snapshot works and reads as empty.
	emptySnap := skiplist.New[string](cmpString).Snapshot()
	if emptySnap.Len() != 0 {
		t.Fatal("empty snapshot Len != 0")
	}
	if _, ok := emptySnap.GetByRank(1); ok {
		t.Fatal("empty snapshot GetByRank(1) should fail")
	}
	if edges, err := emptySnap.TowerEdges(1); err != nil || len(edges) != 0 {
		t.Fatalf("empty snapshot TowerEdges = %v,%v", edges, err)
	}
}

func TestIntKeysGenericSplitMerge(t *testing.T) {
	cmpInt := func(a, b int) int {
		switch {
		case a < b:
			return -1
		case a > b:
			return 1
		default:
			return 0
		}
	}
	l := skiplist.New[int](cmpInt, skiplist.WithMaxLevel[int](6))
	rows := []skiplist.Row[int]{
		{Key: 7, RowID: 1, Level: 2},
		{Key: 1, RowID: 2, Level: 1},
		{Key: 7, RowID: 3, Level: 4},
		{Key: 2, RowID: 4, Level: 3},
		{Key: 1, RowID: 5, Level: 2},
	}
	for _, r := range rows {
		if err := l.Insert(r); err != nil {
			t.Fatal(err)
		}
	}
	want := []skiplist.Row[int]{
		{Key: 1, RowID: 2, Level: 1},
		{Key: 1, RowID: 5, Level: 2},
		{Key: 2, RowID: 4, Level: 3},
		{Key: 7, RowID: 1, Level: 2},
		{Key: 7, RowID: 3, Level: 4},
	}
	// Generic reference check inline.
	ids, _ := l.TowerRowIDs(1)
	for i, w := range want {
		if ids[i] != w.RowID {
			t.Fatalf("int order[%d] = %d want %d", i, ids[i], w.RowID)
		}
		got, ok := l.GetByRank(i + 1)
		if !ok || got != w {
			t.Fatalf("int GetByRank(%d)=%+v,%v want %+v", i+1, got, ok, w)
		}
	}
	a, b, err := l.SplitAt(3)
	if err != nil {
		t.Fatal(err)
	}
	if got := a.RangeKeys(1, 2); len(got) != 3 {
		t.Fatalf("a RangeKeys(1,2) = %+v", got)
	}
	if got := b.RowsByKey(7); len(got) != 2 {
		t.Fatalf("b RowsByKey(7) = %+v", got)
	}
	if err := a.Merge(b); err != nil {
		t.Fatal(err)
	}
	ids, _ = a.TowerRowIDs(1)
	for i, w := range want {
		if ids[i] != w.RowID {
			t.Fatalf("rejoined int order[%d] = %d want %d", i, ids[i], w.RowID)
		}
	}
}

// TestRandomizedSplitMergeDifferential builds a random duplicate-key dataset
// with shuffled insertion, then repeatedly splits at random ranks and merges
// back, checking the structure against the sorted reference after each cycle.
func TestRandomizedSplitMergeDifferential(t *testing.T) {
	const maxLevel = 8
	rng := rand.New(rand.NewSource(424242))
	const n = 300
	rows := make([]skiplist.Row[string], n)
	for i := 0; i < n; i++ {
		rows[i] = skiplist.Row[string]{
			Key:   fmt.Sprintf("k%02d", rng.Intn(12)), // small alphabet -> many dup runs
			RowID: int64(i + 1),
			Level: 1 + rng.Intn(maxLevel),
		}
	}
	want := append([]skiplist.Row[string](nil), rows...)
	// deterministic sort by (Key, RowID)
	for i := 1; i < len(want); i++ {
		for j := i; j > 0; j-- {
			if cmpString(want[j-1].Key, want[j].Key) > 0 ||
				(cmpString(want[j-1].Key, want[j].Key) == 0 && want[j-1].RowID > want[j].RowID) {
				want[j-1], want[j] = want[j], want[j-1]
			} else {
				break
			}
		}
	}

	order := rng.Perm(n)
	l := skiplist.New[string](cmpString, skiplist.WithMaxLevel[string](maxLevel))
	for _, idx := range order {
		if err := l.Insert(rows[idx]); err != nil {
			t.Fatalf("insert: %v", err)
		}
	}
	assertStructure(t, l, want, maxLevel)
	assertAllRanks(t, l, want)

	cur := l
	for cycle := 0; cycle < 12; cycle++ {
		r := 1 + rng.Intn(n-1) // always an interior cut
		a, b, err := cur.SplitAt(r)
		if err != nil {
			t.Fatalf("cycle %d SplitAt(%d): %v", cycle, r, err)
		}
		assertStructure(t, a, want[:r], maxLevel)
		assertStructure(t, b, want[r:], maxLevel)
		if err := a.Merge(b); err != nil {
			t.Fatalf("cycle %d Merge after cut %d: %v", cycle, r, err)
		}
		cur = a
		assertStructure(t, cur, want, maxLevel)
	}
	assertAllRanks(t, cur, want)

	// A snapshot taken after all cycles must equal the original reference.
	snap := cur.Snapshot()
	assertStructure(t, snap, want, maxLevel)
}
