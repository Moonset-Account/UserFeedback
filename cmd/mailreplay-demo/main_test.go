package main

import (
	"strings"
	"testing"
)

// TestRunDemo 真实执行演示场景的完整重放与文本报告，并对题面关键不变量做断言。
// 使用 go test -v 时 t.Log 会打印完整报告，作为本地合成数据的实测证据。
func TestRunDemo(t *testing.T) {
	var buf strings.Builder
	if err := runDemo(&buf); err != nil {
		t.Fatalf("demo run failed: %v", err)
	}
	out := buf.String()

	mustContain := []string{
		"邮件保全重放报告",
		"【合成演示】合同签署版本确认通知",
		"邮箱 alice@example.test",
		"邮箱 bob@example.test",
		"邮箱 dave@example.test",
		"邮箱 legal-team@example.test",
		"分支专属批注：本组适用《补充规则》第 2 条",
		"X-Branch: legal-team",
		"RCPT-ALICE-FINAL",
		"recalled-before-open",
		"already-opened",
		"截止事件 e5-recall-bob 的速览",
	}
	for _, want := range mustContain {
		if !strings.Contains(out, want) {
			t.Errorf("演示报告缺少 %q", want)
		}
	}

	// 信封密送地址不得出现在任何“实际展示内容”行：FormatReport 中展示内容行以
	// 4 个空格开头且不是依据行（依据行形如 "    - [kind] ..."）；邮箱标题与
	// 依据链中出现该邮箱属于台账元数据，不在此检查范围。
	for _, line := range strings.Split(out, "\n") {
		if strings.HasPrefix(line, "    ") && !strings.HasPrefix(line, "    - ") &&
			strings.Contains(line, "counsel-secret@example.test") {
			t.Errorf("展示内容行泄漏信封密送地址: %q", line)
		}
	}

	// BCC 邮箱本身有一份仅到达副本，其渲染内容不得包含该地址。
	if !strings.Contains(out, "邮箱 counsel-secret@example.test") {
		t.Error("演示应包含密送邮箱 counsel-secret 的独立副本台账")
	}

	// 转投边界：dave 的展示块不得包含 e7 的父侧后续批注。
	daveBlock := extractMailboxBlock(out, "邮箱 dave@example.test")
	if strings.Contains(daveBlock, "note-alice-late") || strings.Contains(daveBlock, "转投之后才追加") {
		t.Errorf("dave 快照越过转投边界继承了父侧后续批注:\n%s", daveBlock)
	}
	if !strings.Contains(daveBlock, "note-branch") {
		t.Errorf("dave 应通过转投快照继承 e3 分支批注:\n%s", daveBlock)
	}

	// alice 有两次打开 → 两条已展示版本，且第二次含 e7 后续批注；
	// e10 撤回晚于打开 → 回执不生效。
	aliceBlock := extractMailboxBlock(out, "邮箱 alice@example.test")
	if strings.Count(aliceBlock, "[已展示 #") != 2 {
		t.Errorf("alice 应有 2 条已展示版本:\n%s", aliceBlock)
	}
	if !strings.Contains(aliceBlock, "note-alice-late") {
		t.Errorf("alice 第二次打开应看到 e7 后续批注:\n%s", aliceBlock)
	}
	if !strings.Contains(aliceBlock, "生效=false 判定=already-opened") {
		t.Errorf("alice 晚到撤回应判定不生效:\n%s", aliceBlock)
	}

	t.Logf("\n%s", out)
}

// TestRunFileFixture 以 CLI 的文件路径模式执行根包 testdata 下的合成 JSON
// 场景（测试工作目录为 cmd/mailreplay-demo），验证“读入给定投递树文件 → 报告”链路。
func TestRunFileFixture(t *testing.T) {
	var buf strings.Builder
	if err := runFile(&buf, "../../testdata/synthetic_scenario.json"); err != nil {
		t.Fatalf("runFile fixture failed: %v", err)
	}
	out := buf.String()
	for _, want := range []string{
		"JSON 读入的通知标题",
		"邮箱 alice@example.test",
		"[已展示 #1] 副本 COPY-0002",
		"JSON 分支专属批注",
		"J-RCPT-B",
		"recalled-before-open",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("文件模式报告缺少 %q", want)
		}
	}
	if strings.Contains(out, "json-bcc@example.test") {
		// 依据行可能包含 BCC 邮箱元数据；这里仅要求展示内容行不泄漏。
		for _, line := range strings.Split(out, "\n") {
			if strings.HasPrefix(line, "    ") && !strings.HasPrefix(line, "    - ") &&
				strings.Contains(line, "json-bcc@example.test") {
				t.Errorf("文件模式展示行泄漏 BCC 地址: %q", line)
			}
		}
	}
}

// extractMailboxBlock 提取 FormatReport 中某个邮箱小节（到下一个“----- 邮箱”之前）。
func extractMailboxBlock(report, mailboxHeader string) string {
	start := strings.Index(report, "----- "+mailboxHeader+" -----")
	if start < 0 {
		return ""
	}
	rest := report[start:]
	if end := strings.Index(rest[len("----- "+mailboxHeader+" -----"):], "\n----- 邮箱 "); end >= 0 {
		return rest[:len("----- "+mailboxHeader+" -----")+end]
	}
	return rest
}
