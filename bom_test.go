package bom

import (
	"context"
	"errors"
	"fmt"
	"math"
	"reflect"
	"strings"
	"sync"
	"testing"
)

// ---------------------------------------------------------------------------
// Synthetic fixtures (all local, no external data)
// ---------------------------------------------------------------------------

// headlineVersion is the exact scenario from the task:
//
//	R has two identical child occurrences of the same material C via two
//	seq-ordered lines with different quantities (2 and 3). C has another edge
//	back to R (cycle) plus a normal edge to leaf L.
func headlineVersion(t *testing.T) *Version {
	t.Helper()
	v, err := NewVersion("headline-v1",
		[]Node{
			{ID: "R", Name: "成品总成"},
			{ID: "C", Name: "相同子件"},
			{ID: "L", Name: "末端零件"},
		},
		[]Edge{
			{ID: "e_rc1", Parent: "R", Child: "C", Seq: 1, Qty: 2},
			{ID: "e_rc2", Parent: "R", Child: "C", Seq: 2, Qty: 3},
			{ID: "e_cr", Parent: "C", Child: "R", Seq: 1, Qty: 1},
			{ID: "e_cl", Parent: "C", Child: "L", Seq: 2, Qty: 4},
		})
	if err != nil {
		t.Fatalf("NewVersion headline: %v", err)
	}
	return v
}

// diamondVersion: the same part C is referenced by two parents A and B;
// quantities multiply independently. Includes a shared leaf D reached from C
// and directly from A.
func diamondVersion(t *testing.T) *Version {
	t.Helper()
	v, err := NewVersion("diamond-v1",
		nil,
		[]Edge{
			{ID: "ra", Parent: "R", Child: "A", Seq: 1, Qty: 2},
			{ID: "rb", Parent: "R", Child: "B", Seq: 2, Qty: 5},
			{ID: "ac", Parent: "A", Child: "C", Seq: 1, Qty: 3},
			{ID: "ad", Parent: "A", Child: "D", Seq: 2, Qty: 1},
			{ID: "bc", Parent: "B", Child: "C", Seq: 1, Qty: 4},
			{ID: "cd", Parent: "C", Child: "D", Seq: 1, Qty: 1.5},
		})
	if err != nil {
		t.Fatalf("NewVersion diamond: %v", err)
	}
	return v
}

// branchCycleVersion has a P<->Q edge pair. Whether an edge is a cycle
// depends on the current path's ancestor chain: R->Q->P sees Q->P as normal
// (P is a sibling, not an ancestor), while R->P->Q->P closes a cycle. This
// proves cycle detection is per-path and that branches stop locally.
func branchCycleVersion(t *testing.T) *Version {
	t.Helper()
	v, err := NewVersion("branch-cycle-v1",
		nil,
		[]Edge{
			{ID: "rp", Parent: "R", Child: "P", Seq: 1, Qty: 1},
			{ID: "rq", Parent: "R", Child: "Q", Seq: 2, Qty: 1},
			{ID: "pq", Parent: "P", Child: "Q", Seq: 1, Qty: 1},
			{ID: "pl", Parent: "P", Child: "L", Seq: 2, Qty: 1},
			{ID: "qp", Parent: "Q", Child: "P", Seq: 1, Qty: 1},
			{ID: "qm", Parent: "Q", Child: "M", Seq: 2, Qty: 1},
		})
	if err != nil {
		t.Fatalf("NewVersion branch-cycle: %v", err)
	}
	return v
}

// tieVersion exercises Seq ordering with out-of-order input, equal Seq ties
// resolved by stable input order, and duplicate (parent,child,seq) lines.
func tieVersion(t *testing.T) *Version {
	t.Helper()
	v, err := NewVersion("tie-v1", nil, []Edge{
		{Parent: "T", Child: "C3", Seq: 3, Qty: 1},  // input #0
		{Parent: "T", Child: "C1", Seq: 1, Qty: 1},  // input #1 -> key C1@1
		{Parent: "T", Child: "C2a", Seq: 2, Qty: 1}, // input #2
		{Parent: "T", Child: "C2b", Seq: 2, Qty: 1}, // input #3
		{Parent: "T", Child: "C1", Seq: 1, Qty: 1},  // input #4 -> key C1@1#4
	})
	if err != nil {
		t.Fatalf("NewVersion tie: %v", err)
	}
	return v
}

// chainVersion builds a single deep chain of n edges: N0000 -> N0001 -> ...
func chainVersion(t *testing.T, n int) *Version {
	t.Helper()
	edges := make([]Edge, 0, n)
	for i := 0; i < n; i++ {
		edges = append(edges, Edge{
			ID:     fmt.Sprintf("e%04d", i),
			Parent: NodeID(fmt.Sprintf("N%04d", i)),
			Child:  NodeID(fmt.Sprintf("N%04d", i+1)),
			Seq:    1,
			Qty:    1,
		})
	}
	v, err := NewVersion(fmt.Sprintf("chain-%d", n), nil, edges)
	if err != nil {
		t.Fatalf("NewVersion chain: %v", err)
	}
	return v
}

// ---------------------------------------------------------------------------
// Assertion helpers
// ---------------------------------------------------------------------------

type wantRow struct {
	pathID  string
	node    NodeID
	depth   int
	edgeID  string
	edgeSeq int
	cum     float64
	cycle   bool
	cycleAt NodeID
}

func floatNear(got, want float64) bool {
	return math.Abs(got-want) <= 1e-9*math.Max(1, math.Abs(want))
}

func checkSpecs(t *testing.T, rows []Row, wants []wantRow) {
	t.Helper()
	if len(rows) != len(wants) {
		t.Fatalf("row count = %d, want %d\nrows:\n%s", len(rows), len(wants), dumpRows(rows))
	}
	failed := false
	for i, w := range wants {
		r := rows[i]
		check := func(ok bool, msg string) {
			if !ok {
				t.Errorf("row[%d] %s\n  got: %+v", i, msg, r)
				failed = true
			}
		}
		check(r.RowSeq == int64(i), fmt.Sprintf("RowSeq = %d want %d", r.RowSeq, i))
		check(r.PathID == w.pathID, fmt.Sprintf("PathID = %q want %q", r.PathID, w.pathID))
		check(r.NodeID == w.node, fmt.Sprintf("NodeID = %q want %q", r.NodeID, w.node))
		check(r.Depth == w.depth, fmt.Sprintf("Depth = %d want %d", r.Depth, w.depth))
		check(r.EdgeID == w.edgeID, fmt.Sprintf("EdgeID = %q want %q", r.EdgeID, w.edgeID))
		check(r.EdgeSeq == w.edgeSeq, fmt.Sprintf("EdgeSeq = %d want %d", r.EdgeSeq, w.edgeSeq))
		check(floatNear(r.CumQty, w.cum), fmt.Sprintf("CumQty = %v want %v", r.CumQty, w.cum))
		check(r.IsCycle == w.cycle, fmt.Sprintf("IsCycle = %v want %v", r.IsCycle, w.cycle))
		check(r.CycleAt == w.cycleAt, fmt.Sprintf("CycleAt = %q want %q", r.CycleAt, w.cycleAt))
	}
	if failed {
		t.FailNow()
	}
}

func dumpRows(rows []Row) string {
	var b strings.Builder
	for i, r := range rows {
		fmt.Fprintf(&b, "  [%d] seq=%d path=%s node=%s depth=%d cum=%v cycle=%v cycleAt=%s\n",
			i, r.RowSeq, r.PathID, r.NodeID, r.Depth, r.CumQty, r.IsCycle, r.CycleAt)
	}
	return b.String()
}

func mustAll(t *testing.T, op *Operator, v *Version, root NodeID, order Order) []Row {
	t.Helper()
	rows, err := op.All(context.Background(), v, root, order)
	if err != nil {
		t.Fatalf("All(%s): %v", order.tokenValue(), err)
	}
	return rows
}

// pageAll walks every cursor page with the given size and returns the
// concatenated rows. It is the error-returning core used by the test helper
// and by the concurrency test.
func pageAll(ctx context.Context, op *Operator, v *Version, root NodeID, order Order, pageSize int) ([]Row, error) {
	var got []Row
	after := ""
	for pages := 0; ; pages++ {
		page, err := op.Page(ctx, PageRequest{
			Version: v, Root: root, Order: order, PageSize: pageSize, After: after,
		})
		if err != nil {
			return nil, fmt.Errorf("page %d (size %d, order %s): %w", pages, pageSize, order.tokenValue(), err)
		}
		got = append(got, page.Rows...)
		if !page.HasMore {
			if page.NextCursor != "" {
				return nil, fmt.Errorf("page %d: HasMore=false but NextCursor set", pages)
			}
			return got, nil
		}
		if page.NextCursor == "" {
			return nil, fmt.Errorf("page %d: HasMore=true but empty NextCursor", pages)
		}
		after = page.NextCursor
		if pages > 100000 {
			return nil, errors.New("pagination loop did not terminate")
		}
	}
}

// collectPages is the testing.T-facing wrapper around pageAll.
func collectPages(t *testing.T, op *Operator, v *Version, root NodeID, order Order, pageSize int) []Row {
	t.Helper()
	rows, err := pageAll(context.Background(), op, v, root, order, pageSize)
	if err != nil {
		t.Fatal(err)
	}
	return rows
}

// TestConcurrentReadOnlyUse fans out many independent paginations over the
// same immutable version and operator; every result must equal the full
// scan. Combined with `go test -race` this evidences safe concurrent use.
func TestConcurrentReadOnlyUse(t *testing.T) {
	v := headlineVersion(t)
	op := NewOperator()
	ctx := context.Background()
	wantDFS := mustAll(t, op, v, "R", OrderDFS)
	wantBFS := mustAll(t, op, v, "R", OrderBFS)

	const goroutines = 12
	sizes := []int{1, 2, 3, 5, 7}
	var wg sync.WaitGroup
	errCh := make(chan error, goroutines)
	for g := 0; g < goroutines; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			order := []Order{OrderDFS, OrderBFS}[g%2]
			size := sizes[g%len(sizes)]
			got, err := pageAll(ctx, op, v, "R", order, size)
			if err != nil {
				errCh <- err
				return
			}
			want := wantDFS
			if order == OrderBFS {
				want = wantBFS
			}
			if !reflect.DeepEqual(got, want) {
				errCh <- fmt.Errorf("goroutine %d order=%s size=%d: mismatch (%d vs %d rows)",
					g, order.tokenValue(), size, len(got), len(want))
			}
		}(g)
	}
	wg.Wait()
	close(errCh)
	for err := range errCh {
		t.Error(err)
	}
}

// ---------------------------------------------------------------------------
// Headline scenario: two identical children, one loop back to root
// ---------------------------------------------------------------------------

func TestHeadlineDFSExact(t *testing.T) {
	v := headlineVersion(t)
	rows := mustAll(t, NewOperator(), v, "R", OrderDFS)

	want := []wantRow{
		{pathID: "R", node: "R", depth: 0, edgeID: "", edgeSeq: 0, cum: 1},
		{pathID: "R/e_rc1", node: "C", depth: 1, edgeID: "e_rc1", edgeSeq: 1, cum: 2},
		{pathID: "R/e_rc1/e_cr", node: "R", depth: 2, edgeID: "e_cr", edgeSeq: 1, cum: 2, cycle: true, cycleAt: "R"},
		{pathID: "R/e_rc1/e_cl", node: "L", depth: 2, edgeID: "e_cl", edgeSeq: 2, cum: 8},
		{pathID: "R/e_rc2", node: "C", depth: 1, edgeID: "e_rc2", edgeSeq: 2, cum: 3},
		{pathID: "R/e_rc2/e_cr", node: "R", depth: 2, edgeID: "e_cr", edgeSeq: 1, cum: 3, cycle: true, cycleAt: "R"},
		{pathID: "R/e_rc2/e_cl", node: "L", depth: 2, edgeID: "e_cl", edgeSeq: 2, cum: 12},
	}
	checkSpecs(t, rows, want)

	// The two identical child occurrences must carry distinct path ids and
	// independently multiplied cumulative quantities.
	if rows[1].PathID == rows[4].PathID {
		t.Fatalf("identical children share PathID: %q", rows[1].PathID)
	}
	if rows[1].CumQty != 2 || rows[4].CumQty != 3 {
		t.Fatalf("child cumulative quantities = %v, %v; want 2, 3", rows[1].CumQty, rows[4].CumQty)
	}
	// Cycle rows each belong to their own path and carry the loop multiplier.
	if !rows[2].IsCycle || rows[2].CycleAt != "R" || rows[2].CumQty != 2 {
		t.Fatalf("first cycle row wrong: %+v", rows[2])
	}
	if !rows[5].IsCycle || rows[5].CycleAt != "R" || rows[5].CumQty != 3 {
		t.Fatalf("second cycle row wrong: %+v", rows[5])
	}
	// Path chains preserve the repeated ancestor at the cycle row.
	if got := strings.Join(nodeIDs(rows[2].Path), ","); got != "R,C,R" {
		t.Fatalf("cycle path chain = %q want R,C,R", got)
	}
	// Material names are resolved from the immutable version.
	if rows[1].NodeName != "相同子件" || rows[0].NodeName != "成品总成" {
		t.Fatalf("node names not resolved: %q %q", rows[0].NodeName, rows[1].NodeName)
	}
}

func TestHeadlineBFSExact(t *testing.T) {
	v := headlineVersion(t)
	rows := mustAll(t, NewOperator(), v, "R", OrderBFS)

	want := []wantRow{
		{pathID: "R", node: "R", depth: 0, cum: 1},
		{pathID: "R/e_rc1", node: "C", depth: 1, edgeID: "e_rc1", edgeSeq: 1, cum: 2},
		{pathID: "R/e_rc2", node: "C", depth: 1, edgeID: "e_rc2", edgeSeq: 2, cum: 3},
		{pathID: "R/e_rc1/e_cr", node: "R", depth: 2, edgeID: "e_cr", edgeSeq: 1, cum: 2, cycle: true, cycleAt: "R"},
		{pathID: "R/e_rc1/e_cl", node: "L", depth: 2, edgeID: "e_cl", edgeSeq: 2, cum: 8},
		{pathID: "R/e_rc2/e_cr", node: "R", depth: 2, edgeID: "e_cr", edgeSeq: 1, cum: 3, cycle: true, cycleAt: "R"},
		{pathID: "R/e_rc2/e_cl", node: "L", depth: 2, edgeID: "e_cl", edgeSeq: 2, cum: 12},
	}
	checkSpecs(t, rows, want)
}

func nodeIDs(path []NodeID) []string {
	out := make([]string, len(path))
	for i, n := range path {
		out[i] = string(n)
	}
	return out
}

// ---------------------------------------------------------------------------
// Diamond: same part under two parents -> two independent multiplied paths
// ---------------------------------------------------------------------------

func TestDiamondTwoIndependentPaths(t *testing.T) {
	v := diamondVersion(t)
	op := NewOperator()

	dfs := mustAll(t, op, v, "R", OrderDFS)
	checkSpecs(t, dfs, []wantRow{
		{pathID: "R", node: "R", depth: 0, cum: 1},
		{pathID: "R/ra", node: "A", depth: 1, edgeID: "ra", edgeSeq: 1, cum: 2},
		{pathID: "R/ra/ac", node: "C", depth: 2, edgeID: "ac", edgeSeq: 1, cum: 6},
		{pathID: "R/ra/ac/cd", node: "D", depth: 3, edgeID: "cd", edgeSeq: 1, cum: 9},
		{pathID: "R/ra/ad", node: "D", depth: 2, edgeID: "ad", edgeSeq: 2, cum: 2},
		{pathID: "R/rb", node: "B", depth: 1, edgeID: "rb", edgeSeq: 2, cum: 5},
		{pathID: "R/rb/bc", node: "C", depth: 2, edgeID: "bc", edgeSeq: 1, cum: 20},
		{pathID: "R/rb/bc/cd", node: "D", depth: 3, edgeID: "cd", edgeSeq: 1, cum: 30},
	})

	bfs := mustAll(t, op, v, "R", OrderBFS)
	checkSpecs(t, bfs, []wantRow{
		{pathID: "R", node: "R", depth: 0, cum: 1},
		{pathID: "R/ra", node: "A", depth: 1, edgeID: "ra", edgeSeq: 1, cum: 2},
		{pathID: "R/rb", node: "B", depth: 1, edgeID: "rb", edgeSeq: 2, cum: 5},
		{pathID: "R/ra/ac", node: "C", depth: 2, edgeID: "ac", edgeSeq: 1, cum: 6},
		{pathID: "R/ra/ad", node: "D", depth: 2, edgeID: "ad", edgeSeq: 2, cum: 2},
		{pathID: "R/rb/bc", node: "C", depth: 2, edgeID: "bc", edgeSeq: 1, cum: 20},
		{pathID: "R/ra/ac/cd", node: "D", depth: 3, edgeID: "cd", edgeSeq: 1, cum: 9},
		{pathID: "R/rb/bc/cd", node: "D", depth: 3, edgeID: "cd", edgeSeq: 1, cum: 30},
	})

	// The two C occurrences are distinct paths with distinct products.
	var cRows []Row
	for _, r := range dfs {
		if r.NodeID == "C" && !r.IsCycle {
			cRows = append(cRows, r)
		}
	}
	if len(cRows) != 2 || cRows[0].CumQty != 6 || cRows[1].CumQty != 20 {
		t.Fatalf("C path quantities = %+v; want 6 and 20", cRows)
	}
}

// ---------------------------------------------------------------------------
// Per-path cycle semantics and local branch stopping
// ---------------------------------------------------------------------------

func TestPerPathCycleDetection(t *testing.T) {
	v := branchCycleVersion(t)
	rows := mustAll(t, NewOperator(), v, "R", OrderDFS)

	wantDFS := []wantRow{
		{pathID: "R", node: "R", depth: 0, cum: 1},
		{pathID: "R/rp", node: "P", depth: 1, edgeID: "rp", edgeSeq: 1, cum: 1},
		{pathID: "R/rp/pq", node: "Q", depth: 2, edgeID: "pq", edgeSeq: 1, cum: 1},
		{pathID: "R/rp/pq/qp", node: "P", depth: 3, edgeID: "qp", edgeSeq: 1, cum: 1, cycle: true, cycleAt: "P"},
		{pathID: "R/rp/pq/qm", node: "M", depth: 3, edgeID: "qm", edgeSeq: 2, cum: 1},
		{pathID: "R/rp/pl", node: "L", depth: 2, edgeID: "pl", edgeSeq: 2, cum: 1},
		{pathID: "R/rq", node: "Q", depth: 1, edgeID: "rq", edgeSeq: 2, cum: 1},
		{pathID: "R/rq/qp", node: "P", depth: 2, edgeID: "qp", edgeSeq: 1, cum: 1},
		{pathID: "R/rq/qp/pq", node: "Q", depth: 3, edgeID: "pq", edgeSeq: 1, cum: 1, cycle: true, cycleAt: "Q"},
		{pathID: "R/rq/qp/pl", node: "L", depth: 3, edgeID: "pl", edgeSeq: 2, cum: 1},
		{pathID: "R/rq/qm", node: "M", depth: 2, edgeID: "qm", edgeSeq: 2, cum: 1},
	}
	checkSpecs(t, rows, wantDFS)

	// The cycle branch must not re-expand the repeated ancestor: the cycle
	// row PathID chain ends at the closing edge and no row with path
	// R/rp/pq/qp/<anything> exists.
	for _, r := range rows {
		if strings.HasPrefix(r.PathID, "R/rp/pq/qp/") ||
			strings.HasPrefix(r.PathID, "R/rq/qp/pq/") {
			t.Fatalf("cycle branch was expanded beyond the cycle row: %s", r.PathID)
		}
	}

	bfs := mustAll(t, NewOperator(), v, "R", OrderBFS)
	wantBFS := []wantRow{
		{pathID: "R", node: "R", depth: 0, cum: 1},
		{pathID: "R/rp", node: "P", depth: 1, edgeID: "rp", edgeSeq: 1, cum: 1},
		{pathID: "R/rq", node: "Q", depth: 1, edgeID: "rq", edgeSeq: 2, cum: 1},
		{pathID: "R/rp/pq", node: "Q", depth: 2, edgeID: "pq", edgeSeq: 1, cum: 1},
		{pathID: "R/rp/pl", node: "L", depth: 2, edgeID: "pl", edgeSeq: 2, cum: 1},
		{pathID: "R/rq/qp", node: "P", depth: 2, edgeID: "qp", edgeSeq: 1, cum: 1},
		{pathID: "R/rq/qm", node: "M", depth: 2, edgeID: "qm", edgeSeq: 2, cum: 1},
		{pathID: "R/rp/pq/qp", node: "P", depth: 3, edgeID: "qp", edgeSeq: 1, cum: 1, cycle: true, cycleAt: "P"},
		{pathID: "R/rp/pq/qm", node: "M", depth: 3, edgeID: "qm", edgeSeq: 2, cum: 1},
		{pathID: "R/rq/qp/pq", node: "Q", depth: 3, edgeID: "pq", edgeSeq: 1, cum: 1, cycle: true, cycleAt: "Q"},
		{pathID: "R/rq/qp/pl", node: "L", depth: 3, edgeID: "pl", edgeSeq: 2, cum: 1},
	}
	checkSpecs(t, bfs, wantBFS)
}

func TestSelfLoopAndLeafRoot(t *testing.T) {
	// Self-loop on root: the second row is a cycle and the branch stops.
	v, err := NewVersion("self", []Node{{ID: "R"}}, []Edge{
		{ID: "rr", Parent: "R", Child: "R", Seq: 1, Qty: 2},
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, order := range []Order{OrderDFS, OrderBFS} {
		rows := mustAll(t, NewOperator(), v, "R", order)
		if len(rows) != 2 {
			t.Fatalf("%s: self-loop scan produced %d rows: %s", order.tokenValue(), len(rows), dumpRows(rows))
		}
		if rows[0].PathID != "R" || rows[0].CumQty != 1 {
			t.Fatalf("root row wrong: %+v", rows[0])
		}
		c := rows[1]
		if !c.IsCycle || c.CycleAt != "R" || c.PathID != "R/rr" || c.CumQty != 2 ||
			!reflect.DeepEqual(c.Path, []NodeID{"R", "R"}) {
			t.Fatalf("self-loop cycle row wrong: %+v", c)
		}
	}

	// Root with no edges yields exactly the anchor row for both orders.
	leafOnly, err := NewVersion("leaf-root", []Node{{ID: "R", Name: "Solo"}}, nil)
	if err != nil {
		t.Fatal(err)
	}
	for _, order := range []Order{OrderDFS, OrderBFS} {
		rows := mustAll(t, NewOperator(), leafOnly, "R", order)
		if len(rows) != 1 || rows[0].PathID != "R" || rows[0].NodeName != "Solo" {
			t.Fatalf("leaf-root %s wrong: %+v", order.tokenValue(), rows)
		}
		page, err := NewOperator().Page(context.Background(), PageRequest{
			Version: leafOnly, Root: "R", Order: order, PageSize: 10,
		})
		if err != nil {
			t.Fatal(err)
		}
		if len(page.Rows) != 1 || page.HasMore || page.NextCursor != "" {
			t.Fatalf("leaf-root page wrong: %+v", page)
		}
	}
}

// ---------------------------------------------------------------------------
// Sibling ordering by Seq, stable tie-break and unique path identifiers
// ---------------------------------------------------------------------------

func TestSiblingOrderingBySeq(t *testing.T) {
	v := tieVersion(t)
	for _, order := range []Order{OrderDFS, OrderBFS} {
		rows := mustAll(t, NewOperator(), v, "T", order)
		gotIDs := make([]string, 0, len(rows))
		for _, r := range rows {
			gotIDs = append(gotIDs, r.PathID)
		}
		wantIDs := []string{
			"T",
			"T/C1@1",
			"T/C1@1#4",
			"T/C2a@2",
			"T/C2b@2",
			"T/C3@3",
		}
		if !reflect.DeepEqual(gotIDs, wantIDs) {
			t.Fatalf("%s order = %v\nwant %v", order.tokenValue(), gotIDs, wantIDs)
		}
		// PathIDs must be unique even for duplicate edge lines.
		seen := map[string]bool{}
		for _, id := range gotIDs {
			if seen[id] {
				t.Fatalf("duplicate PathID %q", id)
			}
			seen[id] = true
		}
	}
}

// ---------------------------------------------------------------------------
// Pagination: paged concatenation must equal the full scan exactly
// ---------------------------------------------------------------------------

func TestPaginationMatchesFullScan(t *testing.T) {
	op := NewOperator()
	fixtures := []struct {
		name string
		root NodeID
		v    *Version
	}{
		{"headline", "R", headlineVersion(t)},
		{"diamond", "R", diamondVersion(t)},
		{"branch-cycle", "R", branchCycleVersion(t)},
		{"tie", "T", tieVersion(t)},
		{"chain-20", "N0000", chainVersion(t, 20)},
	}
	pageSizes := []int{1, 2, 3, 4, 5, 8, 13, 100}

	for _, f := range fixtures {
		for _, order := range []Order{OrderDFS, OrderBFS} {
			full := mustAll(t, op, f.v, f.root, order)
			for _, size := range pageSizes {
				paged := collectPages(t, op, f.v, f.root, order, size)
				if !reflect.DeepEqual(paged, full) {
					t.Fatalf("fixture=%s order=%s pageSize=%d: paged rows differ from full scan\n"+
						"paged:\n%sfull:\n%s", f.name, order.tokenValue(), size,
						dumpRows(paged), dumpRows(full))
				}
				for i, r := range paged {
					if r.RowSeq != int64(i) {
						t.Fatalf("fixture=%s order=%s size=%d: RowSeq[%d]=%d",
							f.name, order.tokenValue(), size, i, r.RowSeq)
					}
				}
			}
		}
	}
}

// TestResumeFromLastRow checks the headline requirement that a continuation
// starts exactly at the row after the previous page's last row.
func TestResumeFromLastRow(t *testing.T) {
	v := headlineVersion(t)
	op := NewOperator()
	ctx := context.Background()

	first, err := op.Page(ctx, PageRequest{Version: v, Root: "R", Order: OrderDFS, PageSize: 2})
	if err != nil {
		t.Fatal(err)
	}
	if len(first.Rows) != 2 || first.Rows[1].PathID != "R/e_rc1" {
		t.Fatalf("first page rows wrong: %+v", first.Rows)
	}
	if !first.HasMore || first.NextCursor == "" {
		t.Fatal("first page should carry a cursor")
	}

	// Continuation may omit Order/Root: the cursor is authoritative.
	second, err := op.Page(ctx, PageRequest{Version: v, PageSize: 1, After: first.NextCursor})
	if err != nil {
		t.Fatal(err)
	}
	if len(second.Rows) != 1 {
		t.Fatalf("second page size = %d want 1", len(second.Rows))
	}
	full := mustAll(t, op, v, "R", OrderDFS)
	if !reflect.DeepEqual(second.Rows[0], full[2]) {
		t.Fatalf("resumed row = %+v\nwant full[2] = %+v", second.Rows[0], full[2])
	}
	if second.Rows[0].PathID != "R/e_rc1/e_cr" || !second.Rows[0].IsCycle {
		t.Fatalf("resumed row should be the first cycle row, got %+v", second.Rows[0])
	}

	// Explicit matching order is accepted; conflicting order is rejected.
	_, err = op.Page(ctx, PageRequest{Version: v, Order: OrderBFS, PageSize: 1, After: first.NextCursor})
	if !errors.Is(err, ErrCursorOrder) {
		t.Fatalf("order conflict error = %v, want ErrCursorOrder", err)
	}

	// Scanner.Cursor() -> Page continuation is the same mechanism.
	sc, err := op.Scan(ctx, v, "R", OrderBFS)
	if err != nil {
		t.Fatal(err)
	}
	if _, ok := sc.Next(); !ok { // root
		t.Fatal("scanner root missing")
	}
	if _, ok := sc.Next(); !ok { // first C
		t.Fatal("scanner first child missing")
	}
	tok, err := sc.Cursor()
	if err != nil {
		t.Fatal(err)
	}
	rest, err := op.Page(ctx, PageRequest{Version: v, PageSize: 100, After: tok})
	if err != nil {
		t.Fatal(err)
	}
	bfsFull := mustAll(t, op, v, "R", OrderBFS)
	if !reflect.DeepEqual(rest.Rows, bfsFull[2:]) {
		t.Fatalf("Scanner cursor continuation mismatch:\nrest:\n%s\nwant:\n%s",
			dumpRows(rest.Rows), dumpRows(bfsFull[2:]))
	}
}

// ---------------------------------------------------------------------------
// Cursor binding, integrity and validation
// ---------------------------------------------------------------------------

func TestCursorBindsImmutableVersion(t *testing.T) {
	v1 := headlineVersion(t)
	op := NewOperator()
	ctx := context.Background()

	page, err := op.Page(ctx, PageRequest{Version: v1, Root: "R", Order: OrderDFS, PageSize: 2})
	if err != nil {
		t.Fatal(err)
	}
	tok := page.NextCursor

	// Same explicit ID but changed content -> fingerprint mismatch.
	vChanged, err := NewVersion("headline-v1",
		[]Node{{ID: "R", Name: "成品总成"}, {ID: "C", Name: "相同子件"}, {ID: "L", Name: "末端零件"}},
		[]Edge{
			{ID: "e_rc1", Parent: "R", Child: "C", Seq: 1, Qty: 999},
			{ID: "e_rc2", Parent: "R", Child: "C", Seq: 2, Qty: 3},
			{ID: "e_cr", Parent: "C", Child: "R", Seq: 1, Qty: 1},
			{ID: "e_cl", Parent: "C", Child: "L", Seq: 2, Qty: 4},
		})
	if err != nil {
		t.Fatal(err)
	}
	_, err = op.Page(ctx, PageRequest{Version: vChanged, PageSize: 2, After: tok})
	if !errors.Is(err, ErrVersionMismatch) {
		t.Fatalf("changed-content cursor error = %v, want ErrVersionMismatch", err)
	}

	// Identical content under a different explicit version ID -> ID binding.
	vOtherID, err := NewVersion("headline-v2",
		[]Node{{ID: "R", Name: "成品总成"}, {ID: "C", Name: "相同子件"}, {ID: "L", Name: "末端零件"}},
		[]Edge{
			{ID: "e_rc1", Parent: "R", Child: "C", Seq: 1, Qty: 2},
			{ID: "e_rc2", Parent: "R", Child: "C", Seq: 2, Qty: 3},
			{ID: "e_cr", Parent: "C", Child: "R", Seq: 1, Qty: 1},
			{ID: "e_cl", Parent: "C", Child: "L", Seq: 2, Qty: 4},
		})
	if err != nil {
		t.Fatal(err)
	}
	if vOtherID.Fingerprint() != v1.Fingerprint() {
		t.Fatal("identical content should share fingerprint")
	}
	_, err = op.Page(ctx, PageRequest{Version: vOtherID, PageSize: 2, After: tok})
	if !errors.Is(err, ErrVersionMismatch) {
		t.Fatalf("different-version-id cursor error = %v, want ErrVersionMismatch", err)
	}

	// Garbage and tampered tokens are rejected as invalid cursors.
	parts := strings.Split(tok, ".")
	payload := parts[1]
	if payload[0] == 'A' {
		payload = "B" + payload[1:]
	} else {
		payload = "A" + payload[1:]
	}
	tampered := parts[0] + "." + payload + "." + parts[2]
	for _, bad := range []string{"not-a-cursor", "bomcur1.abc.def", tampered} {
		_, err = op.Page(ctx, PageRequest{Version: v1, PageSize: 2, After: bad})
		if !errors.Is(err, ErrInvalidCursor) {
			t.Fatalf("token %q: error = %v, want ErrInvalidCursor", bad, err)
		}
	}

	// A token issued for root R cannot be reused for another root on the
	// same version (here the tie fixture shares nothing; use diamond root A).
	diamond := diamondVersion(t)
	dPage, err := op.Page(ctx, PageRequest{Version: diamond, Root: "R", Order: OrderDFS, PageSize: 1})
	if err != nil {
		t.Fatal(err)
	}
	_, err = op.Page(ctx, PageRequest{Version: diamond, Root: "A", PageSize: 1, After: dPage.NextCursor})
	if !errors.Is(err, ErrVersionMismatch) {
		t.Fatalf("root-mismatch cursor error = %v, want ErrVersionMismatch", err)
	}
}

func TestCursorCheckpointSizeIsFrontierOnly(t *testing.T) {
	// White-box evidence that pagination does not pre-expand all paths:
	// after the first page of k rows on a 500-edge chain, the DFS cursor
	// holds exactly k stack frames and the BFS cursor holds only the small
	// active FIFO tail -- never 500 path states.
	v := chainVersion(t, 500)
	op := NewOperator()
	ctx := context.Background()

	dPage, err := op.Page(ctx, PageRequest{Version: v, Root: "N0000", Order: OrderDFS, PageSize: 100})
	if err != nil {
		t.Fatal(err)
	}
	cp, err := decodeCursor(dPage.NextCursor)
	if err != nil {
		t.Fatal(err)
	}
	if cp.Emitted != 100 {
		t.Fatalf("DFS emitted = %d want 100", cp.Emitted)
	}
	if len(cp.DFS.Stack) != 100 {
		t.Fatalf("DFS cursor stack frames = %d; want 100 (page-local frontier)", len(cp.DFS.Stack))
	}

	bPage, err := op.Page(ctx, PageRequest{Version: v, Root: "N0000", Order: OrderBFS, PageSize: 100})
	if err != nil {
		t.Fatal(err)
	}
	cpB, err := decodeCursor(bPage.NextCursor)
	if err != nil {
		t.Fatal(err)
	}
	if cpB.Emitted != 100 {
		t.Fatalf("BFS emitted = %d want 100", cpB.Emitted)
	}
	if len(cpB.BFS.Queue) > 4 {
		t.Fatalf("BFS cursor queue tail = %d frames; want O(1) on a chain", len(cpB.BFS.Queue))
	}

	// The lazily paged chain still yields every row in exact chain order.
	paged := collectPages(t, op, v, "N0000", OrderDFS, 37)
	if len(paged) != 501 {
		t.Fatalf("chain rows = %d want 501", len(paged))
	}
	for i, r := range paged {
		wantNode := NodeID(fmt.Sprintf("N%04d", i))
		if r.NodeID != wantNode {
			t.Fatalf("chain row %d node = %s want %s", i, r.NodeID, wantNode)
		}
	}
}

// ---------------------------------------------------------------------------
// Input validation, immutability and context
// ---------------------------------------------------------------------------

func TestVersionValidation(t *testing.T) {
	bad := []struct {
		name  string
		nodes []Node
		edges []Edge
		want  error
	}{
		{"empty node id", []Node{{ID: ""}}, nil, ErrInvalidInput},
		{"duplicate node", []Node{{ID: "R"}, {ID: "R"}}, nil, ErrInvalidInput},
		{"empty parent", nil, []Edge{{Parent: "", Child: "A", Seq: 1, Qty: 1}}, ErrInvalidInput},
		{"empty child", nil, []Edge{{Parent: "R", Child: "", Seq: 1, Qty: 1}}, ErrInvalidInput},
		{"negative qty", nil, []Edge{{Parent: "R", Child: "A", Seq: 1, Qty: -1}}, ErrInvalidInput},
		{"NaN qty", nil, []Edge{{Parent: "R", Child: "A", Seq: 1, Qty: math.NaN()}}, ErrInvalidInput},
		{"Inf qty", nil, []Edge{{Parent: "R", Child: "A", Seq: 1, Qty: math.Inf(1)}}, ErrInvalidInput},
		{"duplicate edge id", nil, []Edge{
			{ID: "dup", Parent: "R", Child: "A", Qty: 1},
			{ID: "dup", Parent: "R", Child: "B", Qty: 1},
		}, ErrInvalidInput},
	}
	for _, tc := range bad {
		t.Run(tc.name, func(t *testing.T) {
			_, err := NewVersion("bad", tc.nodes, tc.edges)
			if !errors.Is(err, tc.want) {
				t.Fatalf("NewVersion error = %v, want %v", err, tc.want)
			}
		})
	}

	op := NewOperator()
	v := headlineVersion(t)
	if _, err := op.Scan(context.Background(), v, "MISSING", OrderDFS); !errors.Is(err, ErrRootNotFound) {
		t.Fatalf("missing root scan error = %v want ErrRootNotFound", err)
	}
	if _, err := op.Page(context.Background(), PageRequest{Version: v, Root: "MISSING", Order: OrderDFS, PageSize: 1}); !errors.Is(err, ErrRootNotFound) {
		t.Fatalf("missing root page error = %v want ErrRootNotFound", err)
	}
	if _, err := op.Page(context.Background(), PageRequest{Version: v, Root: "R", Order: OrderDFS, PageSize: 0}); !errors.Is(err, ErrPageSize) {
		t.Fatalf("page size 0 error = %v want ErrPageSize", err)
	}
	if _, err := op.Page(context.Background(), PageRequest{Version: v, Root: "R", PageSize: 1}); !errors.Is(err, ErrInvalidInput) {
		t.Fatalf("order zero error = %v want ErrInvalidInput", err)
	}
	if _, err := op.Scan(context.Background(), nil, "R", OrderDFS); !errors.Is(err, ErrInvalidInput) {
		t.Fatalf("nil version error = %v want ErrInvalidInput", err)
	}
}

func TestVersionIsImmutableAfterConstruction(t *testing.T) {
	edges := []Edge{{ID: "e1", Parent: "R", Child: "A", Seq: 1, Qty: 2}}
	v, err := NewVersion("immutable", []Node{{ID: "R"}}, edges)
	if err != nil {
		t.Fatal(err)
	}
	// Mutate the caller's slice after construction.
	edges[0].Qty = 999
	edges[0].ID = "hacked"
	// Mutate the defensive accessor copy.
	returned := v.Edges()
	returned[0].Qty = 12345
	returned[0].ID = "also-hacked"

	rows := mustAll(t, NewOperator(), v, "R", OrderDFS)
	if len(rows) != 2 {
		t.Fatalf("rows = %d want 2", len(rows))
	}
	if rows[1].EdgeID != "e1" || rows[1].CumQty != 2 {
		t.Fatalf("version mutation leaked: %+v", rows[1])
	}
	if v.Fingerprint() != v.Fingerprint() { // fingerprint is stable
		t.Fatal("fingerprint changed on repeated call")
	}
}

func TestContextCancellation(t *testing.T) {
	v := chainVersion(t, 100)
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	_, err := NewOperator().Page(ctx, PageRequest{Version: v, Root: "N0000", Order: OrderDFS, PageSize: 10})
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("canceled page error = %v want context.Canceled", err)
	}

	sc, err := NewOperator().Scan(context.Background(), v, "N0000", OrderDFS)
	if err != nil {
		t.Fatal(err)
	}
	ctx2, cancel2 := context.WithCancel(context.Background())
	sc.ctx = ctx2 // simulate cancellation observed by the pull loop
	cancel2()
	if _, ok := sc.Next(); ok {
		t.Fatal("Next after cancellation should return false")
	}
	if !errors.Is(sc.Err(), context.Canceled) {
		t.Fatalf("Scanner.Err = %v want context.Canceled", sc.Err())
	}
}

func TestCursorTokenIsOpaqueAndStable(t *testing.T) {
	v := diamondVersion(t)
	op := NewOperator()
	p1, err := op.Page(context.Background(), PageRequest{Version: v, Root: "R", Order: OrderDFS, PageSize: 3})
	if err != nil {
		t.Fatal(err)
	}
	p2, err := op.Page(context.Background(), PageRequest{Version: v, Root: "R", Order: OrderDFS, PageSize: 3})
	if err != nil {
		t.Fatal(err)
	}
	if p1.NextCursor != p2.NextCursor {
		t.Fatal("same query position produced different cursors")
	}
	if !strings.HasPrefix(p1.NextCursor, "bomcur1.") {
		t.Fatalf("cursor has unexpected prefix: %q", p1.NextCursor)
	}
	if strings.ContainsAny(p1.NextCursor, " \n") {
		t.Fatal("cursor must be a single URL-safe token")
	}
}
