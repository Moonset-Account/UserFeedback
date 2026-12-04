package main

import "testing"

// TestDemoMainSmoke executes the demo program's main function through the
// test runner so the synthetic schedule is actually exercised and its report
// is printed with `go test -v ./cmd/predlock-demo`.
func TestDemoMainSmoke(t *testing.T) {
	main()
}
