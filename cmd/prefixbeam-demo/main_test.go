package main

import "testing"

// TestDemoMain executes the demo end-to-end. The demo exits non-zero (via
// os.Exit) only if the migrated/replayed trace differs from the one-shot
// trace; a clean return means the demonstrated equivalence held. Running
// with -v prints the full per-frame beam listing.
func TestDemoMain(t *testing.T) {
	main()
}
