package main

import "testing"

// TestDemoRun executes the demo scenario end to end. The demo itself calls
// Layout.Verify, so a nil error means every synthetic layout is feasible and
// every record round-trips through the nearest-restart read path.
func TestDemoRun(t *testing.T) {
	if err := run(); err != nil {
		t.Fatalf("demo run: %v", err)
	}
}
