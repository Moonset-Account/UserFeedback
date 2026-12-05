// Command bomdemo runs the synthetic headline scenario from the task through
// the public bom API: two identical child occurrences under root with
// independent cumulative quantities, a cycle edge back to root, and a
// page-by-page consistency check for both traversal orders.
//
// It uses only local in-process synthetic data; it never touches network or
// external systems.
package main

import (
	"context"
	"fmt"
	"io"
	"os"
	"strings"

	"bomexpand"
)

func main() {
	if err := run(os.Stdout); err != nil {
		fmt.Fprintln(os.Stderr, "bomdemo:", err)
		os.Exit(1)
	}
}

// run executes the demo and writes its report to w. It is separated from
// main so the same deterministic scenario can be executed by the package
// tests without spawning a subprocess.
func run(w io.Writer) error {
	v, err := bom.NewVersion("headline-demo",
		[]bom.Node{
			{ID: "R", Name: "成品总成"},
			{ID: "C", Name: "相同子件"},
			{ID: "L", Name: "末端零件"},
		},
		[]bom.Edge{
			{ID: "e_rc1", Parent: "R", Child: "C", Seq: 1, Qty: 2},
			{ID: "e_rc2", Parent: "R", Child: "C", Seq: 2, Qty: 3},
			{ID: "e_cr", Parent: "C", Child: "R", Seq: 1, Qty: 1},
			{ID: "e_cl", Parent: "C", Child: "L", Seq: 2, Qty: 4},
		})
	if err != nil {
		return fmt.Errorf("build version: %w", err)
	}

	op := bom.NewOperator()
	ctx := context.Background()
	failed := false

	for _, order := range []bom.Order{bom.OrderDFS, bom.OrderBFS} {
		name := "DFS"
		if order == bom.OrderBFS {
			name = "BFS"
		}
		rows, err := op.All(ctx, v, "R", order)
		if err != nil {
			return fmt.Errorf("full scan: %w", err)
		}

		fmt.Fprintf(w, "== %s full scan (%d rows) ==\n", name, len(rows))
		for _, r := range rows {
			cycle := ""
			if r.IsCycle {
				cycle = fmt.Sprintf("  CYCLE->%s", r.CycleAt)
			}
			path := strings.Join(nodeStrings(r.Path), "/")
			fmt.Fprintf(w, "  #%d %-20s depth=%d node=%-2s cumQty=%-6g path=%s%s\n",
				r.RowSeq, r.PathID, r.Depth, r.NodeID, r.CumQty, path, cycle)
		}

		// Page with size 2 via cursors and compare the concatenation to the
		// uninterrupted scan.
		var paged []bom.Row
		after := ""
		for {
			page, err := op.Page(ctx, bom.PageRequest{
				Version: v, Root: "R", Order: order, PageSize: 2, After: after,
			})
			if err != nil {
				return fmt.Errorf("page: %w", err)
			}
			paged = append(paged, page.Rows...)
			if !page.HasMore {
				break
			}
			after = page.NextCursor
		}
		if !rowsEqual(paged, rows) {
			failed = true
			fmt.Fprintf(w, "== %s PAGED MISMATCH: %d paged vs %d full rows ==\n",
				name, len(paged), len(rows))
		} else {
			fmt.Fprintf(w, "== %s paged scan (pageSize=2, cursor continuation): identical order, %d rows ==\n",
				name, len(paged))
		}
		fmt.Fprintln(w)
	}

	if failed {
		return fmt.Errorf("paged order did not match full scan")
	}
	fmt.Fprintln(w, "DEMO OK: paged row order matches the full scan for DFS and BFS.")
	return nil
}

func nodeStrings(path []bom.NodeID) []string {
	out := make([]string, len(path))
	for i, n := range path {
		out[i] = string(n)
	}
	return out
}

// rowsEqual compares the fields that define row identity/order in the demo.
func rowsEqual(a, b []bom.Row) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i].RowSeq != b[i].RowSeq || a[i].PathID != b[i].PathID ||
			a[i].NodeID != b[i].NodeID || a[i].Depth != b[i].Depth ||
			a[i].CumQty != b[i].CumQty || a[i].IsCycle != b[i].IsCycle ||
			a[i].CycleAt != b[i].CycleAt {
			return false
		}
	}
	return true
}
