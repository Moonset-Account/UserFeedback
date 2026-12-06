package main

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"

	"blockarc"
)

// TestGenerateExampleSamples builds both deterministic demo samples and writes
// them under ../../examples so the README commands have committed synthetic
// inputs. It also validates them through the public blockarc API.
func TestGenerateExampleSamples(t *testing.T) {
	root, err := filepath.Abs("../..")
	if err != nil {
		t.Fatal(err)
	}
	dir := filepath.Join(root, "examples")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}

	full, err := buildArchive("full")
	if err != nil {
		t.Fatal(err)
	}
	stranded, err := buildArchive("stranded-local")
	if err != nil {
		t.Fatal(err)
	}

	fullPath := filepath.Join(dir, "demo.blockarc")
	strandedPath := filepath.Join(dir, "demo-stranded.blockarc")
	if err := os.WriteFile(fullPath, full, 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(strandedPath, stranded, 0o644); err != nil {
		t.Fatal(err)
	}
	t.Logf("wrote %s (%d bytes)", fullPath, len(full))
	t.Logf("wrote %s (%d bytes)", strandedPath, len(stranded))

	rep, err := blockarc.ReadArchive(bytes.NewReader(full))
	if err != nil {
		t.Fatalf("full sample failed to read: %v", err)
	}
	if rep.Truncated || !rep.EndMarker || len(rep.Members) != 2 || len(rep.Unbound) != 0 {
		t.Fatalf("full demo report unexpected: truncated=%v end=%v members=%d unbound=%+v",
			rep.Truncated, rep.EndMarker, len(rep.Members), rep.Unbound)
	}
	if got := rep.Members[1].Name; got != "归档/2026-12/法务清单-01.txt" {
		t.Fatalf("second member effective name = %q", got)
	}
	if rep.Members[0].ModTime.Unix() != 1700000000 {
		t.Fatalf("global default time not applied: %v", rep.Members[0].ModTime)
	}
	if rep.Members[1].Extra["status"] != "final" {
		t.Fatalf("duplicate status last-wins failed: %q", rep.Members[1].Extra["status"])
	}

	repS, err := blockarc.ReadArchive(bytes.NewReader(stranded))
	if err != nil {
		t.Fatalf("stranded sample failed to read: %v", err)
	}
	if !repS.Truncated || len(repS.Members) != 1 {
		t.Fatalf("stranded demo should keep only the first member: trunc=%v members=%d",
			repS.Truncated, len(repS.Members))
	}
	if len(repS.Unbound) != 1 || repS.Unbound[0].Reason != blockarc.ReasonMissingTarget {
		t.Fatalf("stranded demo should list one missing-target extension: %+v", repS.Unbound)
	}
}
