package main

import (
	"bytes"
	"strings"
	"testing"
)

func TestRunDemoPrintsFeasibleAndExplanation(t *testing.T) {
	var buf bytes.Buffer
	code := run(nil, &buf)
	if code != 0 {
		t.Fatalf("run(demo) exit code = %d, output:\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"合成证物演示",
		"可行接缝区间",
		"w-seam",
		"w-new-post",
		"被新增旁证",
		"不连续",
		"[-32768,-32768]", // printed as [%d,%d] -> "[-32768,-32768]"
		"本地合成",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("demo output missing %q\n--- output ---\n%s", want, out)
		}
	}
}

func TestRunCaseJSONWithAddedEvidence(t *testing.T) {
	var buf bytes.Buffer
	code := run([]string{"-case", "testdata/case.json"}, &buf)
	if code != 0 {
		t.Fatalf("run(case.json) exit code = %d, output:\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"seamcheck case: testdata/case.json",
		"w-new-exact-post",
		"被排除/收缩的接缝片段 2 段",
		"[-9,-9]",
		"[-7,-5]",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("case output missing %q\n--- output ---\n%s", want, out)
		}
	}
}

func TestRunMissingCaseReturnsError(t *testing.T) {
	var buf bytes.Buffer
	code := run([]string{"-case", "testdata/does-not-exist.json"}, &buf)
	if code != 1 {
		t.Fatalf("expected exit code 1 for missing file, got %d", code)
	}
	if !strings.Contains(buf.String(), "读取 case 文件失败") {
		t.Fatalf("expected read error message, got %s", buf.String())
	}
}

func TestRunHelpReturnsZero(t *testing.T) {
	var buf bytes.Buffer
	code := run([]string{"-h"}, &buf)
	if code != 0 {
		t.Fatalf("help exit code = %d", code)
	}
}
