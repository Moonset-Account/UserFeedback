package main

import "testing"

// TestDemoSmoke executes the offline demo end-to-end against synthetic
// certificates. Its printed scenario report is visible with
// `go test -v ./cmd/demo` and serves as executable documentation of the
// decision table.
func TestDemoSmoke(t *testing.T) {
	main()
}
