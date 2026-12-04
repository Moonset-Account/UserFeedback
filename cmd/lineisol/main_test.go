package main

import (
	"bytes"
	"os"
	"strings"
	"testing"
)

// TestRunReportSmoke runs the demo report renderer against the synthetic
// matrix and checks that the acceptance-critical content is present.
func TestRunReportSmoke(t *testing.T) {
	var buf bytes.Buffer
	if err := run(&buf); err != nil {
		t.Fatalf("run: %v", err)
	}
	out := buf.String()
	if len(out) == 0 {
		t.Fatal("report is empty")
	}
	wantSubstrings := []string{
		"线路隔离核算报告",
		"route-headset-A",
		"route-headset-B",
		"route-switch-over",
		"RELEASED_WITH_GEARS",
		"C_BAL=0, C_PHASE=0, C_TAP=0, C_SW=1",
		"3/10", // switch EXT_C mid worst
		"11/80",
		"1/4",
		"3/5",
		"路径1",
		"路径2",
		"和 = 0",
		"EXT_A",
		"EXT_B",
		"EXT_C",
	}
	for _, want := range wantSubstrings {
		if !strings.Contains(out, want) {
			t.Errorf("report missing substring %q", want)
		}
	}
	// The report must not contain the Go zero-value placeholder or fmt
	// formatting-error markers.
	if strings.Contains(out, "<nil>") {
		t.Errorf("report contains <nil>:\n%s", out)
	}
	if strings.Contains(out, "%!") {
		t.Errorf("report contains fmt formatting-error marker:\n%s", out)
	}
	t.Logf("report length = %d bytes", len(out))
}

// TestGenerateDemoReportArtifact renders the acceptance report through the same
// run path as the CLI and persists it under docs/ for the README evidence.
// The test working directory is the package directory cmd/lineisol.
func TestGenerateDemoReportArtifact(t *testing.T) {
	var buf bytes.Buffer
	if err := run(&buf); err != nil {
		t.Fatalf("run: %v", err)
	}
	const path = "../../docs/demo-report.txt"
	if err := os.MkdirAll("../../docs", 0o755); err != nil {
		t.Fatalf("create docs dir: %v", err)
	}
	if err := os.WriteFile(path, buf.Bytes(), 0o644); err != nil {
		t.Fatalf("write %s: %v", path, err)
	}
	t.Logf("wrote %d bytes to %s", buf.Len(), path)
}
