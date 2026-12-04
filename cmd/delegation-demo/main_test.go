package main

import "testing"

// TestRunSmoke executes the full synthetic demo scenario end to end through
// the public library API. It mainly guards the demo against bit-rot; the
// printed report is also visible with `go test -v ./cmd/delegation-demo`.
func TestRunSmoke(t *testing.T) {
	if err := run(); err != nil {
		t.Fatalf("demo run failed: %v", err)
	}
}
