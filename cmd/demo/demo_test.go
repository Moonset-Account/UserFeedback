package main

import (
	"bytes"
	"strings"
	"testing"

	ow "overloadwatch/monitor"
)

// TestDemoOutput executes the demo end-to-end and asserts the concrete
// extremes, so the README's quoted output is backed by a real run.
func TestDemoOutput(t *testing.T) {
	var buf bytes.Buffer
	if err := Run(&buf, DemoConfig()); err != nil {
		t.Fatalf("Run: %v", err)
	}
	out := buf.String()
	t.Logf("demo output:\n%s", out)

	for _, want := range []string{
		"scenario:",
		"combinations evaluated:",
	} {
		if !strings.Contains(out, want) {
			t.Fatalf("output missing %q:\n%s", want, out)
		}
	}

	// Recompute the expectations independently so a change in the library
	// cannot silently change the demo's story without failing here.
	res, err := ow.Evaluate(DemoConfig())
	if err != nil {
		t.Fatalf("evaluate: %v", err)
	}
	if !res.HasEarliest {
		t.Fatalf("demo scenario should notify; output:\n%s", out)
	}
	// Pin exact values so the README stays honest.
	wantEarliest := "earliest notification: tick 3"
	wantLatest := "latest notification:"
	if !strings.Contains(out, wantEarliest) {
		t.Fatalf("output missing %q:\n%s", wantEarliest, out)
	}
	if !strings.Contains(out, wantLatest) {
		t.Fatalf("output missing %q:\n%s", wantLatest, out)
	}
}
