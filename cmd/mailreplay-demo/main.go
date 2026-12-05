// Command mailreplay-demo 演示邮件保全重放库的完整用法。
//
// 不带参数时，使用内置纯本地合成场景（扩组、分支批注、同邮箱多副本、
// 转投快照继承、打开与撤回交错、截止事件）并打印律师可读报告；
// 带一个 JSON 路径参数时，从该文件读入 Scenario（结构见根包 jsonio.go
// 与 testdata/synthetic_scenario.json），重放全部事件并打印报告：
//
//	go run ./cmd/mailreplay-demo
//	go run ./cmd/mailreplay-demo testdata/synthetic_scenario.json
//
// 不访问网络、不接触真实账户。
package main

import (
	"fmt"
	"io"
	"os"

	"mailreplay"
)

func main() {
	var err error
	if len(os.Args) > 1 {
		err = runFile(os.Stdout, os.Args[1])
	} else {
		err = runDemo(os.Stdout)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "demo failed:", err)
		os.Exit(1)
	}
}

// runFile 从本地 JSON 场景文件读入、全量重放并把文本报告写入 w。
func runFile(w io.Writer, path string) error {
	sc, err := mailreplay.LoadScenarioFile(path)
	if err != nil {
		return err
	}
	rep, err := mailreplay.ReplayAll(*sc)
	if err != nil {
		return err
	}
	_, err = io.WriteString(w, mailreplay.FormatReport(rep))
	return err
}

// runDemo 构建内置合成场景、重放并把报告写入 w；同时输出截止事件前缀速览。
func runDemo(w io.Writer) error {
	notice := mailreplay.Notice{
		Subject: "【合成演示】合同签署版本确认通知",
		From:    "legal@example.test",
		Paragraphs: []string{
			"请收件人核对附件中的合同条款，并于 2026-12-10 前回复确认。",
			"本通知的展示版本以投递保全记录为准。",
		},
		To:  []string{"legal-team@example.test"},
		BCC: []string{"counsel-secret@example.test"}, // 仅投递信封，展示时必须剥离
	}

	sc := mailreplay.NewBuilder(notice).
		Named("律师保全重放-合成演示").
		Deliver("e0-deliver-bcc", "bcc-secret", "counsel-secret@example.test").
		Deliver("e1-group-deliver", "group-legal", "legal-team@example.test").
		Expand("e2-expand-team", "group-legal",
			mailreplay.ExpandMember{Ref: "alice", Mailbox: "alice@example.test"},
			mailreplay.ExpandMember{Ref: "bob", Mailbox: "bob@example.test"},
		).
		Annotate("e3-branch-note", "group-legal", "note-branch",
			"分支专属批注：本组适用《补充规则》第 2 条，请重点核对。",
			&mailreplay.Header{Key: "X-Branch", Value: "legal-team"}).
		Open("e4-open-alice-first", "alice").
		Recall("e5-recall-bob", "bob", "误投，撤回").
		Forward("e6-forward-alice-to-dave", "alice",
			mailreplay.ForwardTarget{Ref: "dave", Mailbox: "dave@example.test"}).
		Annotate("e7-alice-later-note", "alice", "note-alice-late",
			"给 alice 副本的后续批注：转投之后才追加，不应进入 dave 的快照。", nil).
		Open("e8-open-dave", "dave").
		Open("e9-open-alice-second", "alice").
		RecallWithReceipt("e10-recall-alice", "alice", "试图撤回已展示副本", "RCPT-ALICE-FINAL").
		Scenario()

	rep, err := mailreplay.ReplayAll(sc)
	if err != nil {
		return err
	}
	if _, err := io.WriteString(w, mailreplay.FormatReport(rep)); err != nil {
		return err
	}

	// 同一场景在截止事件 e5（bob 撤回）处的前缀视图：
	cutoff, err := mailreplay.ReplayUntilEvent(sc, "e5-recall-bob")
	if err != nil {
		return err
	}
	if _, err := fmt.Fprintln(w, "\n===== 截止事件 e5-recall-bob 的速览 ====="); err != nil {
		return err
	}
	for _, mb := range cutoff.Mailboxes {
		led := cutoff.Ledger(mb)
		if _, err := fmt.Fprintf(w, "- %s: displayed=%d arrived=%d\n", mb, len(led.Displayed), len(led.Arrived)); err != nil {
			return err
		}
	}
	return nil
}
