package main

import (
	"bytes"
	"strings"
	"testing"
)

// TestDemoRun executes the standalone demo scenario in-process and checks
// the headline outputs and the paged-vs-full consistency verdict. The full
// report is logged so `go test -v ./cmd/bomdemo` records the actual output.
func TestDemoRun(t *testing.T) {
	var buf bytes.Buffer
	if err := run(&buf); err != nil {
		t.Fatalf("demo run failed: %v\noutput:\n%s", err, buf.String())
	}
	out := buf.String()
	t.Logf("demo output:\n%s", out)

	// Collapse the demo's column padding/newlines for robust substring
	// assertions; the raw report above is the evidence of exact formatting.
	norm := strings.Join(strings.Fields(out), " ")

	required := []string{
		"== DFS full scan (7 rows) ==",
		"#1 R/e_rc1 depth=1 node=C cumQty=2 path=R/C",
		"#2 R/e_rc1/e_cr depth=2 node=R cumQty=2 path=R/C/R CYCLE->R",
		"#3 R/e_rc1/e_cl depth=2 node=L cumQty=8 path=R/C/L",
		"#4 R/e_rc2 depth=1 node=C cumQty=3 path=R/C",
		"#5 R/e_rc2/e_cr depth=2 node=R cumQty=3 path=R/C/R CYCLE->R",
		"#6 R/e_rc2/e_cl depth=2 node=L cumQty=12 path=R/C/L",
		"== BFS full scan (7 rows) ==",
		"#1 R/e_rc1 depth=1 node=C cumQty=2",
		"#2 R/e_rc2 depth=1 node=C cumQty=3",
		"#3 R/e_rc1/e_cr depth=2 node=R cumQty=2 path=R/C/R CYCLE->R",
		"#4 R/e_rc1/e_cl depth=2 node=L cumQty=8",
		"#5 R/e_rc2/e_cr depth=2 node=R cumQty=3 path=R/C/R CYCLE->R",
		"#6 R/e_rc2/e_cl depth=2 node=L cumQty=12",
		"DFS paged scan (pageSize=2, cursor continuation): identical order, 7 rows",
		"BFS paged scan (pageSize=2, cursor continuation): identical order, 7 rows",
		"DEMO OK: paged row order matches the full scan for DFS and BFS.",
	}
	for _, want := range required {
		if !strings.Contains(norm, want) {
			t.Errorf("demo output missing %q", want)
		}
	}
	if t.Failed() {
		t.FailNow()
	}
}
