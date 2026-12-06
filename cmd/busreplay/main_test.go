package main

import (
	"bytes"
	"strings"
	"testing"
)

func TestExecute_HumanOutputPeripheralScenario(t *testing.T) {
	var stdout, stderr bytes.Buffer
	code := execute([]string{"-scenario", "../../testdata/ordering_peripherals.json"}, &stdout, &stderr)
	if code != 0 {
		t.Fatalf("execute exit code=%d stderr=%s", code, stderr.String())
	}
	t.Logf("ordering_peripherals report:\n%s", stdout.String())
	out := stdout.String()
	for _, want := range []string{
		"commit sequence (4)",
		"seq=1   op=load",
		"seq=2   op=periph_write",
		"seq=3   op=periph_read",
		"seq=4   op=load",
		"peripheral access records (2)",
		"first visible exception: none",
		"committed=4 flushed=0 stopped=false",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("human output missing %q\nfull output:\n%s", want, out)
		}
	}
}

func TestExecute_HumanOutputStaleReuseScenario(t *testing.T) {
	var stdout, stderr bytes.Buffer
	code := execute([]string{"-scenario", "../../testdata/fault_path_slot_reuse.json"}, &stdout, &stderr)
	if code != 0 {
		t.Fatalf("execute exit code=%d stderr=%s", code, stderr.String())
	}
	t.Logf("fault_path_slot_reuse report:\n%s", stdout.String())
	out := stdout.String()
	for _, want := range []string{
		"seq=1",
		"op=branch",
		"branch_redirect=true",
		"seq=4",
		"seq=5",
		"seq=6",
		"seq=3   reason=branch_redirect",
		"reason=stale_generation",
		"reason=stale_after_flush",
		"first visible exception: none",
		"committed=5 flushed=1 stopped=false",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("human output missing %q\nfull output:\n%s", want, out)
		}
	}
}

func TestExecute_JSONOutputAndUsage(t *testing.T) {
	var stdout, stderr bytes.Buffer
	code := execute([]string{"-scenario", "../../testdata/ordering_peripherals.json", "-json"}, &stdout, &stderr)
	if code != 0 {
		t.Fatalf("json execute code=%d stderr=%s", code, stderr.String())
	}
	if !strings.Contains(stdout.String(), `"commit_sequence"`) ||
		!strings.Contains(stdout.String(), `"peripherals"`) {
		t.Fatalf("JSON output missing result fields:\n%s", stdout.String())
	}

	stdout.Reset()
	stderr.Reset()
	if code = execute(nil, &stdout, &stderr); code != 2 {
		t.Fatalf("missing -scenario: code=%d, want 2", code)
	}
	if !strings.Contains(stderr.String(), "usage:") {
		t.Fatalf("usage diagnostic missing: %s", stderr.String())
	}

	stdout.Reset()
	stderr.Reset()
	if code = execute([]string{"-scenario", "../../testdata/does_not_exist.json"}, &stdout, &stderr); code != 1 {
		t.Fatalf("missing file: code=%d, want 1", code)
	}
}
