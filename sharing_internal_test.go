package skiplist

import (
	"fmt"
	"math/bits"
	"math/rand"
	"reflect"
	"sort"
	"strings"
	"testing"
)

// edgeRef is a white-box snapshot of one tower edge: the exact node pointers
// and its maintained bottom span. Pointer identity is the evidence that a
// tower segment was reused rather than rebuilt during split/merge.
type edgeRef struct {
	src  *node[string]
	dst  *node[string]
	span int
}

func refEdgesInternal(want []Row[string], level int) []TowerEdge {
	edges := make([]TowerEdge, 0)
	prevRank := 0
	var prevID int64
	for i, r := range want {
		if r.Level >= level {
			rank := i + 1
			edges = append(edges, TowerEdge{FromRowID: prevID, ToRowID: r.RowID, Span: rank - prevRank})
			prevRank = rank
			prevID = r.RowID
		}
	}
	return edges
}

func checkStructureInternal(t *testing.T, l *List[string], want []Row[string], maxLevel int) {
	t.Helper()
	if l.Len() != len(want) {
		t.Fatalf("Len() = %d, want %d", l.Len(), len(want))
	}
	ids, err := l.TowerRowIDs(1)
	if err != nil {
		t.Fatalf("TowerRowIDs(1): %v", err)
	}
	if len(ids) != len(want) {
		t.Fatalf("bottom count %d, want %d", len(ids), len(want))
	}
	for i, w := range want {
		if ids[i] != w.RowID {
			t.Fatalf("bottom order[%d] row %d != want %d (key %q)", i, ids[i], w.RowID, w.Key)
		}
	}
	for lv := 1; lv <= maxLevel; lv++ {
		got, err := l.TowerEdges(lv)
		if err != nil {
			t.Fatalf("TowerEdges(%d): %v", lv, err)
		}
		wantEdges := refEdgesInternal(want, lv)
		if !reflect.DeepEqual(got, wantEdges) {
			t.Fatalf("layer %d edges mismatch (len got=%d want=%d)", lv, len(got), len(wantEdges))
		}
	}
}

// checkLightInternal runs the dense per-cycle invariant checks: length,
// exact bottom order and the exact edge sequence of the sharing layer.
func checkLightInternal(t *testing.T, l *List[string], want []Row[string], checkLayer int) {
	t.Helper()
	if l.Len() != len(want) {
		t.Fatalf("Len() = %d, want %d", l.Len(), len(want))
	}
	ids, err := l.TowerRowIDs(1)
	if err != nil {
		t.Fatalf("TowerRowIDs(1): %v", err)
	}
	if len(ids) != len(want) {
		t.Fatalf("bottom count %d, want %d", len(ids), len(want))
	}
	for i, w := range want {
		if ids[i] != w.RowID {
			t.Fatalf("bottom order[%d] row %d != want %d", i, ids[i], w.RowID)
		}
	}
	gotEdges, err := l.TowerEdges(checkLayer)
	if err != nil {
		t.Fatalf("TowerEdges(%d): %v", checkLayer, err)
	}
	wantEdges := refEdgesInternal(want, checkLayer)
	if !reflect.DeepEqual(gotEdges, wantEdges) {
		t.Fatalf("layer %d edges mismatch (len got=%d want=%d)", checkLayer, len(gotEdges), len(wantEdges))
	}
}

// captureLayerRefs walks one tower layer and records exact edge references,
// plus a map from row node pointer to its current 1-based bottom rank.
func captureLayerRefs(l *List[string], level1 int) ([]edgeRef, map[*node[string]]int) {
	rankOf := make(map[*node[string]]int, l.length)
	i := 0
	for x := l.head.next[0]; x != nil; x = x.next[0] {
		i++
		rankOf[x] = i
	}
	idx := level1 - 1
	refs := make([]edgeRef, 0)
	for src := l.head; src.next[idx] != nil; src = src.next[idx] {
		refs = append(refs, edgeRef{src: src, dst: src.next[idx], span: src.span[idx]})
	}
	return refs, rankOf
}

// prefixRowSegment returns row-to-row edges whose destination rank is at
// most maxRank (the whole edge lies in the untouched prefix).
func prefixRowSegment(refs []edgeRef, rankOf map[*node[string]]int, maxRank int) []edgeRef {
	out := make([]edgeRef, 0)
	for _, e := range refs {
		if _, okS := rankOf[e.src]; !okS {
			continue // head-sourced edge
		}
		rd, okD := rankOf[e.dst]
		if !okD {
			continue
		}
		if rd <= maxRank {
			out = append(out, e)
		}
	}
	return out
}

// suffixRowSegment returns row-to-row edges whose source rank is at least
// minRank (the whole edge lies in the untouched suffix).
func suffixRowSegment(refs []edgeRef, rankOf map[*node[string]]int, minRank int) []edgeRef {
	out := make([]edgeRef, 0)
	for _, e := range refs {
		rs, okS := rankOf[e.src]
		if !okS {
			continue
		}
		if _, okD := rankOf[e.dst]; !okD {
			continue
		}
		if rs >= minRank {
			out = append(out, e)
		}
	}
	return out
}

func assertSameEdgeRefs(t *testing.T, name string, before, after []edgeRef) {
	t.Helper()
	if len(before) != len(after) {
		t.Fatalf("%s segment edge count changed: before=%d after=%d", name, len(before), len(after))
	}
	for i := range before {
		b, a := before[i], after[i]
		if b.src != a.src || b.dst != a.dst || b.span != a.span {
			t.Fatalf("%s edge #%d not shared: before %p->%p span=%d; after %p->%p span=%d",
				name, i, b.src, b.dst, b.span, a.src, a.dst, a.span)
		}
	}
	t.Logf("%s: %d tower edges reused with identical node pointers and spans", name, len(before))
}

func nodeAtRank(l *List[string], rank int) *node[string] {
	x := l.head
	acc := 0
	for i := l.maxLevel - 1; i >= 0; i-- {
		for x.next[i] != nil && acc+x.span[i] <= rank {
			acc += x.span[i]
			x = x.next[i]
		}
	}
	return x
}

// TestHundredKRepeatedSplitMergeSharedSegments is the scale/structure
// verification required by the task: 100,000 rows with a 100-row equal-key
// run straddling the middle rank, 24 repeated middle split/merge cycles at
// varying cuts inside that run, and pointer-identity checks proving that
// tower segments far from the cut are the very same nodes/edges afterwards.
// A snapshot taken before the cycles is checked against the original model
// afterwards.
//
// The fixed grade of row id m is 1 + trailing-zero-count(m), i.e. a
// deterministic skip-list pyramid (layer L is reached by 1/2^(L-1) of the
// rows; the maximum height below 100000 is 17). The grade is supplied with
// each row and never randomized by the index.
func TestHundredKRepeatedSplitMergeSharedSegments(t *testing.T) {
	const n = 100000
	const maxLevel = 20
	const checkLayer = 2 // layer 2 is reached by every even row id (~half rows)

	l := New[string](strings.Compare, WithMaxLevel[string](maxLevel))

	// Synthetic data: key k%05d = i/100 gives contiguous 100-row equal-key
	// groups in sorted order; row ids are unique; levels are fixed per row
	// by the deterministic trailing-zero grade pattern (heights 1..17).
	rows := make([]Row[string], n)
	for i := 0; i < n; i++ {
		rowID := int64(i + 1)
		level := 1 + bits.TrailingZeros64(uint64(rowID))
		rows[i] = Row[string]{
			Key:   fmt.Sprintf("k%05d", i/100),
			RowID: rowID,
			Level: level,
		}
	}
	want := append([]Row[string](nil), rows...)
	sort.Slice(want, func(i, j int) bool {
		if c := strings.Compare(want[i].Key, want[j].Key); c != 0 {
			return c < 0
		}
		return want[i].RowID < want[j].RowID
	})

	// Insert in a deterministic shuffled order to exercise the insertion
	// descent with out-of-order keys.
	order := rand.New(rand.NewSource(20261204)).Perm(n)
	for _, idx := range order {
		if err := l.Insert(rows[idx]); err != nil {
			t.Fatalf("insert row %d: %v", rows[idx].RowID, err)
		}
	}

	// Initial full structural verification against the reference model.
	checkStructureInternal(t, l, want, maxLevel)
	for i, w := range want {
		got, ok := l.GetByRank(i + 1)
		if !ok || got != w {
			t.Fatalf("initial GetByRank(%d)=%+v,%v", i+1, got, ok)
		}
		r, ok := l.RankOfRow(w.RowID)
		if !ok || r != i+1 {
			t.Fatalf("initial RankOfRow(%d)=%d,%v", w.RowID, r, ok)
		}
	}
	t.Logf("initial build verified: %d rows, tower layers 1..%d exact against reference", n, maxLevel)

	// Locate the equal-key group containing the middle rank 50000 and pick
	// cuts strictly inside / at its boundaries.
	midIndex := 50000 - 1 // 0-based index of 1-based rank 50000
	midKey := want[midIndex].Key
	gStart := sort.Search(n, func(i int) bool { return want[i].Key >= midKey })
	gEnd := sort.Search(n, func(i int) bool { return want[i].Key > midKey })
	groupSize := gEnd - gStart
	if groupSize != 100 {
		t.Fatalf("middle equal-key group size = %d, want 100", groupSize)
	}
	if !(gStart < midIndex && midIndex < gEnd) {
		t.Fatalf("middle rank not inside located group: gStart=%d gEnd=%d mid=%d", gStart, gEnd, midIndex)
	}
	t.Logf("middle equal-key run: key=%q ranks %d..%d (%d rows); rank 50000 is inside",
		midKey, gStart+1, gEnd, groupSize)

	cuts := []int{
		gStart + 50, // rank 49950, deep inside the run
		gStart + 75, // 49975
		gStart + 1,  // 49901, first row of the run
		gEnd - 1,    // 49999, last-but-one
		gEnd,        // 50000, run boundary
		gStart + 25, // 49925
		gStart + 80, // 49980
		gStart + 60, // 49960
	}

	// Point-in-time snapshot and pre-cycle evidence.
	snap := l.Snapshot()
	snapEdgesBefore, err := snap.TowerEdges(checkLayer)
	if err != nil {
		t.Fatal(err)
	}
	edgesLayerBefore, err := l.TowerEdges(checkLayer)
	if err != nil {
		t.Fatal(err)
	}
	refsBefore, rankBefore := captureLayerRefs(l, checkLayer)
	prefixLimit := gStart - 1000 // ranks <= 48900, far from every cut
	suffixStart := gEnd + 1000   // ranks >= 51000, far from every cut
	prefixBefore := prefixRowSegment(refsBefore, rankBefore, prefixLimit)
	suffixBefore := suffixRowSegment(refsBefore, rankBefore, suffixStart)
	if len(prefixBefore) < 10000 || len(suffixBefore) < 10000 {
		t.Fatalf("segment evidence too small: prefix=%d suffix=%d", len(prefixBefore), len(suffixBefore))
	}
	// A fixed row node deep in the prefix must survive all cycles.
	anchorRank := 12345
	anchorBefore := nodeAtRank(l, anchorRank)

	// Repeated middle split/merge cycles. Every cycle gets dense bottom-order
	// and sharing-layer checks; all configured tower layers are fully
	// compared on a periodic subset and once more on the rejoined final list.
	const cycles = 24
	cur := l
	for cycle := 0; cycle < cycles; cycle++ {
		r := cuts[cycle%len(cuts)]
		a, b, err := cur.SplitAt(r)
		if err != nil {
			t.Fatalf("cycle %d SplitAt(%d): %v", cycle, r, err)
		}
		checkLightInternal(t, a, want[:r], checkLayer)
		checkLightInternal(t, b, want[r:], checkLayer)
		if cycle%6 == 0 {
			checkStructureInternal(t, a, want[:r], maxLevel)
			checkStructureInternal(t, b, want[r:], maxLevel)
		}

		if err := a.Merge(b); err != nil {
			t.Fatalf("cycle %d Merge after cut %d: %v", cycle, r, err)
		}
		cur = a
		checkLightInternal(t, cur, want, checkLayer)
		if cycle%6 == 0 {
			checkStructureInternal(t, cur, want, maxLevel)
		}
	}
	t.Logf("completed %d split/merge cycles at cuts %v", cycles, cuts)

	// Full all-layer structural verification of the final rejoined list.
	checkStructureInternal(t, cur, want, maxLevel)

	// Final full rank verification on the rejoined list.
	for i, w := range want {
		got, ok := cur.GetByRank(i + 1)
		if !ok || got != w {
			t.Fatalf("final GetByRank(%d)=%+v,%v", i+1, got, ok)
		}
		r, ok := cur.RankOfRow(w.RowID)
		if !ok || r != i+1 {
			t.Fatalf("final RankOfRow(%d)=%d,%v", w.RowID, r, ok)
		}
	}

	// The full checked-layer logical traversal is restored exactly.
	edgesLayerAfter, err := cur.TowerEdges(checkLayer)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(edgesLayerAfter, edgesLayerBefore) {
		t.Fatalf("layer %d full edge sequence not restored after cycles", checkLayer)
	}

	// Uninvolved tower segments must be the same shared node objects/edges.
	refsAfter, rankAfter := captureLayerRefs(cur, checkLayer)
	prefixAfter := prefixRowSegment(refsAfter, rankAfter, prefixLimit)
	suffixAfter := suffixRowSegment(refsAfter, rankAfter, suffixStart)
	assertSameEdgeRefs(t, "prefix ranks<="+itoa(prefixLimit), prefixBefore, prefixAfter)
	assertSameEdgeRefs(t, "suffix ranks>="+itoa(suffixStart), suffixBefore, suffixAfter)

	anchorAfter := nodeAtRank(cur, anchorRank)
	if anchorAfter != anchorBefore {
		t.Fatalf("anchor node at rank %d was replaced: before=%p after=%p", anchorRank, anchorBefore, anchorAfter)
	}
	t.Logf("anchor row at rank %d keeps same node pointer %p", anchorRank, anchorBefore)

	// The pre-cycle snapshot is untouched by all split/merge activity.
	if snap.Len() != n {
		t.Fatalf("snapshot Len = %d, want %d", snap.Len(), n)
	}
	snapRows := snap.Rows()
	if !reflect.DeepEqual(snapRows, want) {
		t.Fatal("snapshot rows differ from original model after cycles")
	}
	snapEdgesAfter, err := snap.TowerEdges(checkLayer)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(snapEdgesAfter, snapEdgesBefore) {
		t.Fatalf("snapshot layer %d edges changed after split/merge cycles", checkLayer)
	}
	if got, ok := snap.GetByRank(50000); !ok || got != want[49999] {
		t.Fatalf("snapshot rank 50000 = %+v,%v", got, ok)
	}
	if r, ok := snap.RankOfRow(want[77777].RowID); !ok || r != 77778 {
		t.Fatalf("snapshot RankOfRow(%d) = %d,%v", want[77777].RowID, r, ok)
	}
	t.Logf("snapshot verified unchanged: %d rows, layer-%d edges identical", n, checkLayer)
}

func itoa(i int) string { return fmt.Sprintf("%d", i) }
