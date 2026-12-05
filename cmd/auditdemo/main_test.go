package main

import (
	"bytes"
	"os"
	"strings"
	"testing"
)

// TestDemoScenarioOutput executes the synthetic demo main and checks the key
// observable lines. It keeps the runnable example honest under `go test ./...`
// in environments where `go run` is unavailable.
func TestDemoScenarioOutput(t *testing.T) {
	originalStdout := os.Stdout
	readPipe, writePipe, err := os.Pipe()
	if err != nil {
		t.Fatalf("os.Pipe: %v", err)
	}
	os.Stdout = writePipe
	t.Cleanup(func() { os.Stdout = originalStdout })

	main()

	if err := writePipe.Close(); err != nil {
		t.Fatalf("close pipe: %v", err)
	}
	var captured bytes.Buffer
	if _, err := captured.ReadFrom(readPipe); err != nil {
		t.Fatalf("read demo output: %v", err)
	}
	output := captured.String()
	t.Logf("auditdemo output:\n%s", output)

	wantLines := []string{
		`frame 1 "aa": 1 stable decision(s)`,
		`start=0 consumed=1 rule=0 name="a->A" output="A"`,
		`frame 2 "babc": 2 stable decision(s)`,
		`start=1 consumed=2 rule=1 name="ab->B" output="B"`,
		`start=3 consumed=3 rule=2 name="abc->C" output="C"`,
		`frame 3 "x": 1 stable decision(s)`,
		`=> downstream output="ABC" total consumed=7/7`,
		`after frame "a": decisions=0 consumed=0`,
		`start=0 consumed=2 rule=1 name="ab" output="X"`,
		`EOF-with-a: start=0 consumed=1 rule=0 name="a" output="X"`,
		`checkpoint after frame "aa": pending="a" consumed=1`,
		`restored+replayed complete output="ABC"; equals full run: true`,
	}
	for _, want := range wantLines {
		if !strings.Contains(output, want) {
			t.Errorf("demo output missing %q", want)
		}
	}
	if t.Failed() {
		t.Fatalf("full demo output was:\n%s", output)
	}
}
