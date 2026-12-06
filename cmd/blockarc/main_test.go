package main

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"blockarc"
)

// TestCLIEndToEnd builds the blockarc CLI and the mksample generator with the
// real Go toolchain, generates synthetic samples, and executes the CLI exactly
// as a user would. This is genuine subprocess verification of the documented
// command-line interface (the library itself is covered by the root package
// tests).
func TestCLIEndToEnd(t *testing.T) {
	goBin, err := exec.LookPath("go")
	if err != nil {
		t.Skip("go toolchain not available on PATH")
	}
	wd, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	root := filepath.Clean(filepath.Join(wd, "..", ".."))
	if _, err := os.Stat(filepath.Join(root, "go.mod")); err != nil {
		t.Fatalf("cannot locate module root from %s: %v", wd, err)
	}

	binDir := t.TempDir()
	cliBin := filepath.Join(binDir, "blockarc"+exeSuffix())
	genBin := filepath.Join(binDir, "mksample"+exeSuffix())

	build := func(out, pkg string) {
		t.Helper()
		ctx, cancel := context.WithTimeout(context.Background(), 120*time.Second)
		defer cancel()
		cmd := exec.CommandContext(ctx, goBin, "build", "-o", out, pkg)
		cmd.Dir = root
		var outBuf strings.Builder
		cmd.Stdout = &outBuf
		cmd.Stderr = &outBuf
		if err := cmd.Run(); err != nil {
			t.Fatalf("go build %s failed: %v\n%s", pkg, err, outBuf.String())
		}
	}
	build(cliBin, "./cmd/blockarc")
	build(genBin, "./cmd/mksample")

	fullPath := filepath.Join(binDir, "full.blockarc")
	strandedPath := filepath.Join(binDir, "stranded.blockarc")

	runGen := func(mode, out string) {
		t.Helper()
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		cmd := exec.CommandContext(ctx, genBin, "-mode", mode, "-out", out)
		var buf strings.Builder
		cmd.Stdout = &buf
		cmd.Stderr = &buf
		if err := cmd.Run(); err != nil {
			t.Fatalf("mksample %s failed: %v\n%s", mode, err, buf.String())
		}
		t.Logf("mksample %s: %s", mode, strings.TrimSpace(buf.String()))
	}
	runGen("full", fullPath)
	runGen("stranded-local", strandedPath)

	runCLI := func(args ...string) (int, string) {
		t.Helper()
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		cmd := exec.CommandContext(ctx, cliBin, args...)
		var buf strings.Builder
		cmd.Stdout = &buf
		cmd.Stderr = &buf
		err := cmd.Run()
		code := 0
		if ee, ok := err.(*exec.ExitError); ok {
			code = ee.ExitCode()
		} else if err != nil {
			t.Fatalf("running CLI: %v\n%s", err, buf.String())
		}
		return code, buf.String()
	}

	// Human summary on the complete sample.
	code, summary := runCLI("-input", fullPath, "-summary")
	if code != 0 {
		t.Fatalf("summary exit code %d; output:\n%s", code, summary)
	}
	t.Logf("--- blockarc -summary (full) ---\n%s", summary)
	for _, want := range []string{
		"Confirmed members: 2",
		"report-01.txt",
		"归档/2026-12/法务清单-01.txt",
		"normal 512-byte header",
		"global extension record",
		"local extension record",
		"declared record",
	} {
		if !strings.Contains(summary, want) {
			t.Errorf("summary missing %q", want)
		}
	}
	if strings.Contains(summary, "Unbound extensions (1") {
		t.Errorf("full sample must not list unbound extensions:\n%s", summary)
	}

	// JSON mode decodes back into the public Report type.
	code, jsonOut := runCLI("-input", fullPath)
	if code != 0 {
		t.Fatalf("json exit code %d; output:\n%s", code, jsonOut)
	}
	var rep blockarc.Report
	if err := json.Unmarshal([]byte(jsonOut), &rep); err != nil {
		t.Fatalf("CLI JSON output is not a blockarc.Report: %v\n%s", err, jsonOut)
	}
	if len(rep.Members) != 2 || rep.Truncated || len(rep.Unbound) != 0 {
		t.Fatalf("JSON report wrong: members=%d trunc=%v unbound=%d", len(rep.Members), rep.Truncated, len(rep.Unbound))
	}
	if rep.Members[1].Name != "归档/2026-12/法务清单-01.txt" {
		t.Errorf("JSON second name = %q", rep.Members[1].Name)
	}
	if rep.Members[1].Extra["status"] != "final" {
		t.Errorf("JSON duplicate key resolution = %q", rep.Members[1].Extra["status"])
	}

	// Truncated/stranded sample: exit 0 (report is the result), summary lists
	// the unbound local extension with its reason.
	code, strandedSummary := runCLI("-input", strandedPath, "-summary")
	if code != 0 {
		t.Fatalf("stranded summary exit code %d; output:\n%s", code, strandedSummary)
	}
	t.Logf("--- blockarc -summary (stranded-local) ---\n%s", strandedSummary)
	for _, want := range []string{
		"Truncated:       true",
		"Confirmed members: 1",
		"Unbound extensions (1",
		blockarc.ReasonMissingTarget,
		"kind=local",
		"evidence-note",
	} {
		if !strings.Contains(strandedSummary, want) {
			t.Errorf("stranded summary missing %q", want)
		}
	}

	// Hard error on a missing file -> exit 1.
	code, errOut := runCLI("-input", filepath.Join(binDir, "nope.bar"))
	if code != 1 {
		t.Errorf("missing file exit code = %d, want 1 (output: %s)", code, errOut)
	}
	if !strings.Contains(errOut, "blockarc:") {
		t.Errorf("error output should be prefixed blockarc:, got %q", errOut)
	}

	// Usage error -> exit 2.
	code, _ = runCLI()
	if code != 2 {
		t.Errorf("no-args exit code = %d, want 2", code)
	}
}

func exeSuffix() string {
	if runtime.GOOS == "windows" {
		return ".exe"
	}
	return ""
}
