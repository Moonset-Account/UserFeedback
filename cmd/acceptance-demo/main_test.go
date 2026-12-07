package main

import (
	"bytes"
	"strings"
	"testing"
)

// TestRunDemo executes the synthetic demo end-to-end through the public
// library API and asserts that every required witness section is produced.
// Run with `go test -v ./cmd/acceptance-demo` to inspect the full report.
func TestRunDemoProducesWitnesses(t *testing.T) {
	var buf bytes.Buffer
	if err := run(&buf); err != nil {
		t.Fatalf("demo run failed: %v", err)
	}
	out := buf.String()

	wantSubstrings := []string{
		"签发策略验收库",
		"【场景 1】安全",
		"结论状态: safe",
		"最弱交集保证 G = [op-c]（强度 1 个必然诚实运营方）",
		"把 G 追加为失信组后结论 = conflict-possible（重新打开冲突=true）",
		"【场景 2】冲突",
		"结论状态: conflict-possible",
		"见证类型: overlap-collusion",
		"失信组见证: coalition-ab = [op-a, op-b]",
		"【场景 3】轮换交叉核对",
		"旧策略状态: safe",
		"新策略状态: conflict-possible",
		"新旧合取（过渡窗口）状态: safe",
		"[轮换风险]",
	}
	for _, want := range wantSubstrings {
		if !strings.Contains(out, want) {
			t.Errorf("demo output missing expected substring %q\n--- output ---\n%s", want, out)
		}
	}

	// The demo must stay purely offline and contain no network endpoint.
	if strings.Contains(out, "http://") || strings.Contains(out, "https://") {
		t.Errorf("demo output unexpectedly references a network endpoint")
	}
	t.Logf("demo report:\n%s", out)
}
