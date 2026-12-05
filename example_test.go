package mailreplay_test

import (
	"fmt"
	"strings"

	"mailreplay"
)

// ExampleReplay_lawyerQuery 演示律师视角的典型查询：
// 构造一棵含扩组、分支批注、打开与撤回的投递树，截止到某个事件，
// 按邮箱读取“已展示版本”台账，并确认展示文本已剥离信封密送地址。
func ExampleReplay_lawyerQuery() {
	notice := mailreplay.Notice{
		Subject:    "通知：材料补正",
		From:       "legal@example.com",
		Paragraphs: []string{"请在三日内补正授权文件。"},
		To:         []string{"team@example.com"},
		BCC:        []string{"counsel-bcc@example.com"},
	}
	sc := mailreplay.NewBuilder(notice).
		Named("律师保全示例").
		Deliver("e-group", "group-team", "team@example.com").
		Expand("e-expand", "group-team",
			mailreplay.ExpandMember{Ref: "alice", Mailbox: "alice@example.com"},
			mailreplay.ExpandMember{Ref: "bob", Mailbox: "bob@example.com"},
		).
		Annotate("e-note", "group-team", "note-1", "分支批注：本分支适用补充条款第 3 条。",
			&mailreplay.Header{Key: "X-Branch", Value: "team"}).
		Open("e-open-alice", "alice").
		Recall("e-recall-bob", "bob", "误发").
		Scenario()

	// 截止到 alice 打开之后、bob 撤回这一事件本身（包含该事件）。
	rep, err := mailreplay.ReplayUntilEvent(sc, "e-recall-bob")
	if err != nil {
		panic(err)
	}

	alice := rep.Ledger("alice@example.com")
	fmt.Printf("alice displayed=%d arrived=%d\n", len(alice.Displayed), len(alice.Arrived))
	dv := alice.Displayed[0]
	fmt.Println("open-event:", dv.Open.EventID)
	fmt.Println("has-bcc-address:", strings.Contains(dv.Display, "counsel-bcc@example.com"))
	fmt.Println("has-branch-note:", strings.Contains(dv.Display, "补充条款第 3 条"))

	bob := rep.Ledger("bob@example.com")
	fmt.Printf("bob arrived=%d status=%s recall-effective=%v\n",
		len(bob.Arrived), bob.Arrived[0].Status, bob.Arrived[0].Recall.Effective)

	// Output:
	// alice displayed=1 arrived=0
	// open-event: e-open-alice
	// has-bcc-address: false
	// has-branch-note: true
	// bob arrived=1 status=recalled-before-open recall-effective=true
}
