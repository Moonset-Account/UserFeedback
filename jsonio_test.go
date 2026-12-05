package mailreplay_test

import (
	"encoding/json"
	"strings"
	"testing"

	"mailreplay"
)

// TestLoadScenarioJSONFixture 从 testdata 下的本地合成 JSON 读入完整场景
// （标题/正文段/收件人/密送人 + 五类树操作）并完成重放断言。
func TestLoadScenarioJSONFixture(t *testing.T) {
	sc, err := mailreplay.LoadScenarioFile("testdata/synthetic_scenario.json")
	if err != nil {
		t.Fatalf("LoadScenarioFile: %v", err)
	}
	if sc.Notice.Subject != "JSON 读入的通知标题" || len(sc.Notice.Paragraphs) != 2 {
		t.Fatalf("JSON notice 读入错误: %+v", sc.Notice)
	}
	if len(sc.Notice.To) != 1 || sc.Notice.To[0] != "team@example.test" ||
		len(sc.Notice.BCC) != 1 || sc.Notice.BCC[0] != "json-bcc@example.test" {
		t.Fatalf("JSON 收件人/密送人读入错误: To=%v BCC=%v", sc.Notice.To, sc.Notice.BCC)
	}
	if len(sc.Events) != 5 {
		t.Fatalf("应有 5 个事件，实际 %d", len(sc.Events))
	}

	rep := replayAllOK(t, *sc)
	if len(rep.Copies) != 3 {
		t.Fatalf("应有 group/a/b 三份副本，实际 %d", len(rep.Copies))
	}

	alice := rep.Ledger("alice@example.test")
	if len(alice.Displayed) != 1 {
		t.Fatalf("JSON 场景 alice 应有 1 条展示: %+v", alice)
	}
	dv := alice.Displayed[0]
	if dv.Open.EventID != "j-open-a" || dv.CopyID != "COPY-0002" {
		t.Errorf("alice 展示定位错误: %+v", dv)
	}
	for _, want := range []string{"JSON 读入的通知标题", "JSON 正文第一段", "JSON 分支专属批注", "X-J-Branch: yes"} {
		if !strings.Contains(dv.Display, want) {
			t.Errorf("JSON 场景 alice 展示缺少 %q:\n%s", want, dv.Display)
		}
	}
	if strings.Contains(dv.Display, "json-bcc@example.test") {
		t.Errorf("JSON 场景展示泄漏 BCC 地址:\n%s", dv.Display)
	}

	bob := rep.Ledger("bob@example.test")
	if len(bob.Arrived) != 1 || bob.Arrived[0].Status != mailreplay.ArrivalRecalled {
		t.Fatalf("JSON 场景 bob 应被撤回仅到达: %+v", bob.Arrived)
	}
	if bob.Arrived[0].Recall == nil || !bob.Arrived[0].Recall.Effective ||
		bob.Arrived[0].Recall.ReceiptID != "J-RCPT-B" {
		t.Errorf("JSON 场景 bob 回执错误: %+v", bob.Arrived[0].Recall)
	}

	team := rep.Ledger("team@example.test")
	if len(team.Arrived) != 1 || len(team.Displayed) != 0 {
		t.Fatalf("组别名副本未打开，应仅到达: %+v", team)
	}
}

func TestParseScenarioBadJSON(t *testing.T) {
	if _, err := mailreplay.ParseScenario([]byte("{not valid json")); err == nil {
		t.Fatal("非法 JSON 应返回错误")
	}
	if _, err := mailreplay.LoadScenarioFile("testdata/does-not-exist.json"); err == nil {
		t.Fatal("不存在的文件应返回错误")
	}
}

// TestScenarioJSONRoundTrip 验证内存场景 → JSON → 场景的往返重放结果一致。
func TestScenarioJSONRoundTrip(t *testing.T) {
	original := branchScenario()
	data, err := mailreplay.MarshalScenario(original)
	if err != nil {
		t.Fatal(err)
	}
	var raw map[string]json.RawMessage
	if err := json.Unmarshal(data, &raw); err != nil {
		t.Fatalf("序列化结果应为合法 JSON: %v", err)
	}
	parsed, err := mailreplay.ParseScenario(data)
	if err != nil {
		t.Fatal(err)
	}
	rep1 := replayAllOK(t, original)
	rep2 := replayAllOK(t, *parsed)
	if got1, got2 := mailreplay.FormatReport(rep1), mailreplay.FormatReport(rep2); got1 != got2 {
		t.Fatalf("JSON 往返后重放报告不一致\n--- original ---\n%s\n--- roundtrip ---\n%s", got1, got2)
	}
}
