package main

import (
	"bytes"
	"strings"
	"testing"
)

// TestDemoRun executes the in-process synthetic demo and asserts the key
// traceable correction lines. It also logs the full report so `go test -v`
// shows the exact offline-correction output.
func TestDemoRun(t *testing.T) {
	var buf bytes.Buffer
	run(&buf)
	out := buf.String()
	t.Logf("demo report:\n%s", out)

	required := []string{
		"== scenario 1: one stuck request blocks four planned slots ==",
		"stats: clients=1 ticks=9 measured=2 corrections=4 pauseSuppressed=0",
		"correction CORR-client-1-0001: missed@T+5s delay=20s window=0 -> blocker block-1 unblock@T+25s",
		"correction CORR-client-1-0004: missed@T+20s delay=5s window=2 -> blocker block-1 unblock@T+25s",
		"== scenario 2: long stall spanning two 10s windows ==",
		"correction CORR-client-2-0001: missed@T+9s delay=5s window=0 -> blocker long-block unblock@T+14s",
		"window [T+0s, T+10s) index=0 total=2 measured=1 correction=1 sum=11s blockers=[long-block]",
		"window [T+10s, T+20s) index=1 total=5 measured=1 correction=4 sum=11s blockers=[long-block]",
	}
	for _, line := range required {
		if !strings.Contains(out, line) {
			t.Errorf("demo output missing expected line:\n  %q\nfull output:\n%s", line, out)
		}
	}
}
