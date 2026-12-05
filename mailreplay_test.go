package mailreplay_test

import (
	"errors"
	"strings"
	"testing"

	"mailreplay"
)

// ---------- 测试辅助 ----------

func replayOK(t *testing.T, sc mailreplay.Scenario, cutoff mailreplay.Cutoff) *mailreplay.Report {
	t.Helper()
	rep, err := mailreplay.Replay(sc, cutoff)
	if err != nil {
		t.Fatalf("Replay 返回意外错误: %v", err)
	}
	if rep == nil {
		t.Fatal("Replay 返回 nil report")
	}
	return rep
}

func replayAllOK(t *testing.T, sc mailreplay.Scenario) *mailreplay.Report {
	t.Helper()
	return replayOK(t, sc, mailreplay.AtEnd())
}

func copyByRef(t *testing.T, rep *mailreplay.Report, ref string) mailreplay.CopyView {
	t.Helper()
	for _, c := range rep.Copies {
		if c.Ref == ref {
			return c
		}
	}
	t.Fatalf("未找到 Ref=%s 的副本；现有 Ref: %v", ref, refsOf(rep))
	return mailreplay.CopyView{}
}

func refsOf(rep *mailreplay.Report) []string {
	out := make([]string, 0, len(rep.Copies))
	for _, c := range rep.Copies {
		out = append(out, c.Ref)
	}
	return out
}

func displayedByCopy(led *mailreplay.Ledger, copyID string) *mailreplay.DisplayedVersion {
	for i := range led.Displayed {
		if led.Displayed[i].CopyID == copyID {
			return &led.Displayed[i]
		}
	}
	return nil
}

func arrivedByCopy(led *mailreplay.Ledger, copyID string) *mailreplay.ArrivedVersion {
	for i := range led.Arrived {
		if led.Arrived[i].CopyID == copyID {
			return &led.Arrived[i]
		}
	}
	return nil
}

func basisEventSet(basis []mailreplay.Evidence) map[string]bool {
	out := make(map[string]bool)
	for _, e := range basis {
		out[e.EventID] = true
	}
	return out
}

func appliedEvent(rep *mailreplay.Report, eventID string) *mailreplay.AppliedEvent {
	for i := range rep.Events {
		if rep.Events[i].EventID == eventID {
			return &rep.Events[i]
		}
	}
	return nil
}

// ---------- 1. 展示渲染与密送地址剥离 ----------

func TestRenderStripsEnvelopeOnlyBCC(t *testing.T) {
	notice := mailreplay.Notice{
		Subject:    "保密通知",
		From:       "legal@example.com",
		Paragraphs: []string{"第一段：请查收。", "第二段：按时回复。"},
		To:         []string{"alice@example.com", "bob@example.com"},
		BCC:        []string{"carol@example.com"},
		Headers: []mailreplay.Header{
			{Key: "Bcc", Value: "carol@example.com"}, // 原始抓包混入的密送信头
			{Key: "X-Envelope-Trace", Value: "rcpt-to=carol@example.com; queue=q1"},
			{Key: "Cc", Value: "cc1@example.com"},
		},
	}
	content := mailreplay.OriginalContent(notice)
	got := mailreplay.Render(content, notice.BCC)

	if strings.Contains(got, "carol@example.com") {
		t.Fatalf("展示文本泄漏了仅存在于信封的 BCC 地址:\n%s", got)
	}
	if !strings.Contains(got, "[密送地址已隐藏]") {
		t.Fatalf("泄漏到非密送信头的 BCC 地址应被脱敏，实际输出:\n%s", got)
	}
	if strings.Contains(strings.ToLower(got), "bcc:") {
		t.Fatalf("Bcc 信头行应整体丢弃，实际输出:\n%s", got)
	}
	for _, want := range []string{"保密通知", "第一段：请查收。", "第二段：按时回复。",
		"alice@example.com", "bob@example.com", "cc1@example.com", "From: legal@example.com"} {
		if !strings.Contains(got, want) {
			t.Errorf("展示文本缺少应保留内容 %q；实际:\n%s", want, got)
		}
	}

	// 正常路径：BCC 只在 Notice.BCC 中，Content 根本不含它。
	clean := mailreplay.Notice{
		Subject: "S", Paragraphs: []string{"P"}, To: []string{"a@x"}, BCC: []string{"secret-bcc@x"},
	}
	gotClean := mailreplay.Render(mailreplay.OriginalContent(clean), clean.BCC)
	if strings.Contains(gotClean, "secret-bcc@x") {
		t.Fatalf("正常路径下 BCC 地址不应出现:\n%s", gotClean)
	}

	// 边界：同一地址同时是 To 收件人，则它是可见收件人，必须保留。
	both := mailreplay.Notice{
		Subject: "S", Paragraphs: []string{"P"},
		To:  []string{"carol@example.com"},
		BCC: []string{"carol@example.com"},
	}
	gotBoth := mailreplay.Render(mailreplay.OriginalContent(both), both.BCC)
	if !strings.Contains(gotBoth, "carol@example.com") {
		t.Fatalf("同时出现在 To 信头的地址属于可见收件人，不应被剥离:\n%s", gotBoth)
	}
}

func TestNormalizeMailbox(t *testing.T) {
	cases := map[string]string{
		"  Alice@Example.COM ": "alice@example.com",
		"Bob@X":                "bob@x",
		"":                     "",
	}
	for in, want := range cases {
		if got := mailreplay.NormalizeMailbox(in); got != want {
			t.Errorf("NormalizeMailbox(%q)=%q, want %q", in, got, want)
		}
	}
}

// ---------- 2. 正常场景：收件人/密送人/打开/仅到达 + 截止事件 ----------

func basicScenario() mailreplay.Scenario {
	return mailreplay.Scenario{
		Name: "基础通知",
		Notice: mailreplay.Notice{
			Subject:    "关于续约的通知",
			From:       "legal@example.com",
			Paragraphs: []string{"请于本周五前确认续约意向。", "附件清单见门户。"},
			To:         []string{"alice@example.com", "bob@example.com"},
			BCC:        []string{"carol@example.com"},
		},
		Events: []mailreplay.Event{
			{ID: "e-deliver-alice", Kind: mailreplay.KindDeliver,
				Deliver: &mailreplay.DeliverSpec{Ref: "copy-alice", Mailbox: "alice@example.com"}},
			{ID: "e-deliver-bob", Kind: mailreplay.KindDeliver,
				Deliver: &mailreplay.DeliverSpec{Ref: "copy-bob", Mailbox: "bob@example.com"}},
			{ID: "e-deliver-carol", Kind: mailreplay.KindDeliver,
				Deliver: &mailreplay.DeliverSpec{Ref: "copy-carol", Mailbox: "carol@example.com"}},
			{ID: "e-open-alice", Kind: mailreplay.KindOpen,
				Open: &mailreplay.OpenSpec{Ref: "copy-alice", At: "2026-12-01T09:00:00Z"}},
		},
	}
}

func TestBasicLedgerDisplayedAndArrived(t *testing.T) {
	sc := basicScenario()
	rep := replayAllOK(t, sc)

	if len(rep.Copies) != 3 {
		t.Fatalf("应有 3 份副本，实际 %d", len(rep.Copies))
	}
	if rep.Copies[0].CopyID != "COPY-0001" || rep.Copies[0].Ref != "copy-alice" {
		t.Errorf("首副本编号异常: %+v", rep.Copies[0])
	}
	if got, want := strings.Join(rep.Mailboxes, ","), "alice@example.com,bob@example.com,carol@example.com"; got != want {
		t.Errorf("Mailboxes 排序/内容=%q, want %q", got, want)
	}

	alice := rep.Ledger("ALICE@EXAMPLE.COM") // 大小写规范化查询
	if alice == nil {
		t.Fatal("缺少 alice 台账")
	}
	if len(alice.Displayed) != 1 || len(alice.Arrived) != 0 {
		t.Fatalf("alice 台账分类错误: displayed=%d arrived=%d", len(alice.Displayed), len(alice.Arrived))
	}
	dv := alice.Displayed[0]
	if dv.CopyID != "COPY-0001" || dv.Open.EventID != "e-open-alice" || dv.Open.Seq != 4 {
		t.Errorf("展示版本定位错误: %+v", dv)
	}
	if dv.Open.Content.Subject != "关于续约的通知" || len(dv.Open.Content.Paragraphs) != 2 {
		t.Errorf("打开快照内容错误: %+v", dv.Open.Content)
	}
	for _, want := range []string{"关于续约的通知", "请于本周五前确认续约意向。", "附件清单见门户。",
		"From: legal@example.com", "To: alice@example.com, bob@example.com"} {
		if !strings.Contains(dv.Display, want) {
			t.Errorf("alice 展示文本缺少 %q:\n%s", want, dv.Display)
		}
	}
	if strings.Contains(dv.Display, "carol@example.com") {
		t.Errorf("alice 展示文本不应包含密送地址 carol:\n%s", dv.Display)
	}
	basis := basisEventSet(dv.Basis)
	if !basis["e-deliver-alice"] || !basis["e-open-alice"] {
		t.Errorf("展示依据缺少到达/打开事件: %v", basis)
	}

	bob := rep.Ledger("bob@example.com")
	if len(bob.Displayed) != 0 || len(bob.Arrived) != 1 {
		t.Fatalf("bob 应只有 1 条到达版本: %+v", bob)
	}
	av := bob.Arrived[0]
	if av.Status != mailreplay.ArrivalOnly || av.CopyID != "COPY-0002" {
		t.Errorf("bob 到达版本状态错误: %+v", av)
	}
	if av.Arrival.EventID != "e-deliver-bob" || len(av.Content.Paragraphs) != 2 {
		t.Errorf("bob 到达依据/内容错误: %+v", av)
	}
	if strings.Contains(av.Display, "carol@example.com") {
		t.Errorf("bob 到达渲染不应包含密送地址:\n%s", av.Display)
	}
	if !basisEventSet(av.Basis)["e-deliver-bob"] {
		t.Errorf("bob 依据应包含 e-deliver-bob: %+v", av.Basis)
	}

	carol := rep.Ledger("carol@example.com")
	if len(carol.Arrived) != 1 || carol.Arrived[0].Status != mailreplay.ArrivalOnly {
		t.Fatalf("carol（BCC）应有 1 条仅到达记录: %+v", carol)
	}
	// 关键：即便查询的是密送收件人本人，产生的展示内容也不得出现信封密送地址。
	if strings.Contains(carol.Arrived[0].Display, "carol@example.com") {
		t.Errorf("密送收件人副本的展示内容仍泄漏其 BCC 地址:\n%s", carol.Arrived[0].Display)
	}

	if len(rep.Events) != 4 {
		t.Fatalf("应有 4 条事件审计，实际 %d", len(rep.Events))
	}
	for _, ae := range rep.Events {
		if !ae.OK {
			t.Errorf("事件 %s 处理失败: %s", ae.EventID, ae.Message)
		}
	}
	if ae := appliedEvent(rep, "e-open-alice"); ae == nil || len(ae.CopyIDs) != 1 || ae.CopyIDs[0] != "COPY-0001" {
		t.Errorf("open 事件审计副本编号错误: %+v", ae)
	}

	reportText := mailreplay.FormatReport(rep)
	for _, want := range []string{"邮件保全重放报告", "邮箱 alice@example.com", "[已展示 #1]", "e-open-alice", "依据链", "邮箱 carol@example.com", "[只证实到达 #1]"} {
		if !strings.Contains(reportText, want) {
			t.Errorf("FormatReport 缺少 %q", want)
		}
	}
}

func TestCutoffEventPrefixes(t *testing.T) {
	sc := basicScenario()

	// 截止到 bob 投递：alice 的打开（事件 4）与 carol 投递（事件 3 中 carol 是 seq3）
	// 注意事件顺序：alice=1 bob=2 carol=3 open=4。截止 e-deliver-bob=seq2。
	rep := replayOK(t, sc, mailreplay.AtEvent("e-deliver-bob"))
	if rep.Cutoff.Mode != "event" || rep.Cutoff.Seq != 2 {
		t.Fatalf("cutoff 回显错误: %+v", rep.Cutoff)
	}
	if got := strings.Join(rep.Mailboxes, ","); got != "alice@example.com,bob@example.com" {
		t.Fatalf("截止 seq2 邮箱集合错误: %s", got)
	}
	if alice := rep.Ledger("alice@example.com"); len(alice.Displayed) != 0 || len(alice.Arrived) != 1 {
		t.Fatalf("截止点早于打开，alice 应仅到达: %+v", alice)
	}

	// 截止到 carol 投递（seq3）：三份副本都在，但无人打开。
	repSeq3 := replayOK(t, sc, mailreplay.AtSeq(3))
	if len(repSeq3.Copies) != 3 {
		t.Fatalf("seq3 应有 3 份副本")
	}
	for _, mb := range repSeq3.Mailboxes {
		led := repSeq3.Ledger(mb)
		if len(led.Displayed) != 0 || len(led.Arrived) != 1 {
			t.Errorf("seq3 邮箱 %s 不应有展示: displayed=%d arrived=%d", mb, len(led.Displayed), len(led.Arrived))
		}
	}

	// 截止到打开事件：alice 展示成立。
	repOpen := replayOK(t, sc, mailreplay.AtEvent("e-open-alice"))
	if len(repOpen.Ledger("alice@example.com").Displayed) != 1 {
		t.Fatal("截止到打开事件应产生 alice 展示版本")
	}
}

func TestCutoffErrors(t *testing.T) {
	sc := basicScenario()
	if _, err := mailreplay.Replay(sc, mailreplay.AtEvent("does-not-exist")); err == nil {
		t.Fatal("未知截止事件应报错")
	} else {
		var re *mailreplay.ReplayError
		if !errors.As(err, &re) || re.EventID != "does-not-exist" {
			t.Fatalf("应返回可定位的 ReplayError，实际: %v", err)
		}
	}
	if _, err := mailreplay.Replay(sc, mailreplay.AtSeq(99)); err == nil {
		t.Fatal("越界序号应报错")
	}
}

// ---------- 3. 扩组 + 同邮箱多副本 + 分支批注 + 撤回交错 ----------

func branchScenario() mailreplay.Scenario {
	return mailreplay.Scenario{
		Name: "扩组批注撤回交错",
		Notice: mailreplay.Notice{
			Subject:    "合规复核通知",
			From:       "compliance@example.com",
			Paragraphs: []string{"第一条：请核对合同编号。", "第二条：请补充授权材料。"},
			To:         []string{"legal-team@example.com"},
			BCC:        []string{"audit-bcc@example.com"},
		},
		Events: []mailreplay.Event{
			{ID: "e-group-deliver", Kind: mailreplay.KindDeliver,
				Deliver: &mailreplay.DeliverSpec{Ref: "group-legal", Mailbox: "legal-team@example.com"}},
			{ID: "e-expand-team", Kind: mailreplay.KindExpand,
				Expand: &mailreplay.ExpandSpec{SourceRef: "group-legal", Members: []mailreplay.ExpandMember{
					{Ref: "mem-alice", Mailbox: "alice@example.com"},
					{Ref: "mem-bob", Mailbox: "bob@example.com"},
				}}},
			{ID: "e-direct-alice", Kind: mailreplay.KindDeliver,
				Deliver: &mailreplay.DeliverSpec{Ref: "direct-alice", Mailbox: "alice@example.com"}},
			{ID: "e-annotate-branch", Kind: mailreplay.KindAnnotate,
				Annotate: &mailreplay.AnnotateSpec{
					TargetRef: "group-legal",
					Annotation: mailreplay.Annotation{
						ID:     "note-alpha",
						Text:   "分支专属批注：团队成员须重点核对第二条。",
						Header: &mailreplay.Header{Key: "X-Branch", Value: "legal-alpha"},
					},
				}},
			{ID: "e-open-mem-alice", Kind: mailreplay.KindOpen,
				Open: &mailreplay.OpenSpec{Ref: "mem-alice"}},
			{ID: "e-recall-bob", Kind: mailreplay.KindRecall,
				Recall: &mailreplay.RecallSpec{Ref: "mem-bob", Reason: "收件人错误"}},
			{ID: "e-open-direct-alice", Kind: mailreplay.KindOpen,
				Open: &mailreplay.OpenSpec{Ref: "direct-alice"}},
			{ID: "e-recall-mem-alice", Kind: mailreplay.KindRecall,
				Recall: &mailreplay.RecallSpec{Ref: "mem-alice", ReceiptID: "RCPT-ALICE-001"}},
		},
	}
}

func TestGroupExpansionSameMailboxDistinctVersions(t *testing.T) {
	sc := branchScenario()
	rep := replayAllOK(t, sc)

	// 四份副本，编号独立且按创建顺序。
	wantIDs := map[string]string{
		"group-legal":  "COPY-0001",
		"mem-alice":    "COPY-0002",
		"mem-bob":      "COPY-0003",
		"direct-alice": "COPY-0004",
	}
	if len(rep.Copies) != 4 {
		t.Fatalf("应有 4 份副本，实际 %d", len(rep.Copies))
	}
	for ref, wantID := range wantIDs {
		if c := copyByRef(t, rep, ref); c.CopyID != wantID {
			t.Errorf("Ref %s CopyID=%s, want %s", ref, c.CopyID, wantID)
		}
	}
	idSet := map[string]bool{}
	for _, c := range rep.Copies {
		if idSet[c.CopyID] {
			t.Fatalf("CopyID 不唯一: %s", c.CopyID)
		}
		idSet[c.CopyID] = true
	}

	alice := rep.Ledger("alice@example.com")
	if len(alice.Displayed) != 2 {
		t.Fatalf("同一邮箱 alice 应有 2 条已展示版本（扩组副本 + 直接投递副本），实际 %d", len(alice.Displayed))
	}
	branchView := displayedByCopy(alice, "COPY-0002")
	directView := displayedByCopy(alice, "COPY-0004")
	if branchView == nil || directView == nil {
		t.Fatalf("缺少 alice 的两条展示版本: %+v", alice.Displayed)
	}
	if !strings.Contains(branchView.Display, "分支专属批注：团队成员须重点核对第二条。") ||
		!strings.Contains(branchView.Display, "X-Branch: legal-alpha") ||
		!strings.Contains(branchView.Display, "〔分支批注 note-alpha〕") {
		t.Errorf("扩组分支副本应展示分支批注与批注信头:\n%s", branchView.Display)
	}
	if strings.Contains(directView.Display, "分支专属") || strings.Contains(directView.Display, "X-Branch") {
		t.Errorf("直接投递副本不属于该分支，不应看到分支批注:\n%s", directView.Display)
	}
	if strings.Contains(branchView.Display, "audit-bcc@example.com") || strings.Contains(directView.Display, "audit-bcc@example.com") {
		t.Error("展示内容泄漏 BCC 地址 audit-bcc@example.com")
	}
	if branchView.Recall == nil || branchView.Recall.Effective ||
		branchView.Recall.ReceiptID != "RCPT-ALICE-001" || branchView.Recall.Reason != "already-opened" {
		t.Errorf("已打开后的撤回回执应不生效且回显显式回执号: %+v", branchView.Recall)
	}
	if directView.Recall != nil {
		t.Errorf("直接投递副本没有撤回事件，Recall 应为 nil: %+v", directView.Recall)
	}
	bb := basisEventSet(branchView.Basis)
	for _, eid := range []string{"e-expand-team", "e-annotate-branch", "e-open-mem-alice", "e-recall-mem-alice"} {
		if !bb[eid] {
			t.Errorf("分支展示依据缺少事件 %s: %v", eid, bb)
		}
	}

	// Bob：撤回先于打开 → 仅到达且撤回生效。
	bob := rep.Ledger("bob@example.com")
	if len(bob.Displayed) != 0 || len(bob.Arrived) != 1 {
		t.Fatalf("bob 分类错误: displayed=%d arrived=%d", len(bob.Displayed), len(bob.Arrived))
	}
	bobArr := bob.Arrived[0]
	if bobArr.Status != mailreplay.ArrivalRecalled || bobArr.CopyID != "COPY-0003" {
		t.Errorf("bob 应为撤回生效的仅到达版本: %+v", bobArr)
	}
	if bobArr.Recall == nil || !bobArr.Recall.Effective || bobArr.Recall.ReceiptID != "RECALL-RCPT-006" {
		t.Errorf("bob 撤回回执错误: %+v", bobArr.Recall)
	}
	if !basisEventSet(bobArr.Basis)["e-recall-bob"] {
		t.Errorf("bob 依据应含撤回事件: %+v", bobArr.Basis)
	}
	if ae := appliedEvent(rep, "e-recall-bob"); ae == nil || ae.Receipt == nil || !ae.Receipt.Effective {
		t.Errorf("e-recall-bob 审计回执应为生效: %+v", ae)
	}
	if ae := appliedEvent(rep, "e-recall-mem-alice"); ae == nil || ae.Receipt == nil || ae.Receipt.Effective {
		t.Errorf("e-recall-mem-alice 审计回执应为不生效: %+v", ae)
	}

	// 组别名邮箱自身是一份独立副本；批注事件作用于分支根，实时内容含批注，
	// 但其到达快照（出生版本）仍为原始两段——版本边界可追溯。
	group := copyByRef(t, rep, "group-legal")
	if len(group.Content.Paragraphs) != 3 || group.Content.Paragraphs[2].AnnotationID != "note-alpha" {
		t.Errorf("分支根副本实时内容应追加批注段: %+v", group.Content.Paragraphs)
	}
	groupLedger := rep.Ledger("legal-team@example.com")
	if len(groupLedger.Arrived) != 1 || len(groupLedger.Displayed) != 0 {
		t.Fatalf("组副本未打开，应仅到达: %+v", groupLedger)
	}
	if len(groupLedger.Arrived[0].Content.Paragraphs) != 2 {
		t.Errorf("到达版本应封存出生快照（原始两段），批注属于之后的分支事件")
	}

	// 兄弟隔离：bob 被撤回不影响 alice 的两份展示版本。
	if len(rep.Ledger("alice@example.com").Displayed) != 2 {
		t.Error("兄弟副本撤回不应影响 alice 的已展示版本")
	}
}

func TestBranchScenarioCutoffInterleaving(t *testing.T) {
	sc := branchScenario()

	// 截止到 bob 撤回（seq6）：mem-alice 已打开（seq5）→ 分支版已展示；
	// direct-alice 的打开在 seq7 → 仍是仅到达；mem-alice 的撤回在 seq8 → 不出现回执。
	rep := replayOK(t, sc, mailreplay.AtEvent("e-recall-bob"))
	alice := rep.Ledger("alice@example.com")
	if len(alice.Displayed) != 1 || alice.Displayed[0].CopyID != "COPY-0002" {
		t.Fatalf("seq6 时 alice 应只有分支副本 1 条展示: %+v", alice.Displayed)
	}
	if alice.Displayed[0].Recall != nil {
		t.Error("seq8 的撤回尚在截止点之后，不应出现在报告中")
	}
	if len(alice.Arrived) != 1 || alice.Arrived[0].CopyID != "COPY-0004" ||
		alice.Arrived[0].Status != mailreplay.ArrivalOnly {
		t.Fatalf("seq6 时 direct-alice 应仅到达: %+v", alice.Arrived)
	}
	bob := rep.Ledger("bob@example.com")
	if len(bob.Arrived) != 1 || bob.Arrived[0].Status != mailreplay.ArrivalRecalled {
		t.Fatalf("seq6 时 bob 应已被撤回: %+v", bob.Arrived)
	}

	// 截止到批注事件（seq4）：还没有任何打开，全部副本仅到达；
	// 且 mem-alice 的到达快照是扩组时的无批注版本。
	repAtAnnotate := replayOK(t, sc, mailreplay.AtEvent("e-annotate-branch"))
	for _, mb := range repAtAnnotate.Mailboxes {
		led := repAtAnnotate.Ledger(mb)
		if len(led.Displayed) != 0 {
			t.Errorf("批注截止点不应有展示记录（邮箱 %s）", mb)
		}
	}
	memAlice := arrivedByCopy(repAtAnnotate.Ledger("alice@example.com"), "COPY-0002")
	if memAlice == nil || strings.Contains(memAlice.Display, "分支专属") {
		t.Fatalf("扩组到达快照不应包含之后才追加的批注: %+v", memAlice)
	}
}

// ---------- 4. 转投快照继承的精确边界 ----------

func forwardScenario() mailreplay.Scenario {
	return mailreplay.Scenario{
		Name: "转投快照继承",
		Notice: mailreplay.Notice{
			Subject:    "转投继承测试",
			From:       "root@example.com",
			Paragraphs: []string{"原始段0：母版内容。"},
			To:         []string{"alice@example.com"},
			BCC:        []string{"env-bcc@example.com"},
			Headers:    []mailreplay.Header{{Key: "X-Original", Value: "v1"}},
		},
		Events: []mailreplay.Event{
			{ID: "e-deliver-alice", Kind: mailreplay.KindDeliver,
				Deliver: &mailreplay.DeliverSpec{Ref: "alice", Mailbox: "alice@example.com"}},
			{ID: "e-anno-a1", Kind: mailreplay.KindAnnotate,
				Annotate: &mailreplay.AnnotateSpec{TargetRef: "alice", Annotation: mailreplay.Annotation{
					ID: "note-a1", Text: "父批注A（首次转投前）", Header: &mailreplay.Header{Key: "X-Branch-A", Value: "A1"},
				}}},
			{ID: "e-fwd-dave", Kind: mailreplay.KindForward,
				Forward: &mailreplay.ForwardSpec{SourceRef: "alice", Targets: []mailreplay.ForwardTarget{
					{Ref: "dave", Mailbox: "dave@example.com"},
				}}},
			{ID: "e-anno-a2", Kind: mailreplay.KindAnnotate,
				Annotate: &mailreplay.AnnotateSpec{TargetRef: "alice", Annotation: mailreplay.Annotation{
					ID: "note-a2", Text: "父批注B（首次转投后）",
				}}},
			{ID: "e-fwd-erin", Kind: mailreplay.KindForward,
				Forward: &mailreplay.ForwardSpec{SourceRef: "alice", Targets: []mailreplay.ForwardTarget{
					{Ref: "erin", Mailbox: "erin@example.com"},
				}}},
			{ID: "e-anno-dave", Kind: mailreplay.KindAnnotate,
				Annotate: &mailreplay.AnnotateSpec{TargetRef: "dave", Annotation: mailreplay.Annotation{
					ID: "note-d", Text: "戴夫分支批注D", Header: &mailreplay.Header{Key: "X-Branch-D", Value: "D1"},
				}}},
			{ID: "e-open-dave", Kind: mailreplay.KindOpen, Open: &mailreplay.OpenSpec{Ref: "dave"}},
			{ID: "e-open-erin", Kind: mailreplay.KindOpen, Open: &mailreplay.OpenSpec{Ref: "erin"}},
			{ID: "e-open-alice", Kind: mailreplay.KindOpen, Open: &mailreplay.OpenSpec{Ref: "alice"}},
			{ID: "e-recall-alice", Kind: mailreplay.KindRecall,
				Recall: &mailreplay.RecallSpec{Ref: "alice", Reason: "母版撤回"}},
		},
	}
}

func TestForwardInheritsOnlyVisibleSnapshot(t *testing.T) {
	sc := forwardScenario()
	rep := replayAllOK(t, sc)

	dave := rep.Ledger("dave@example.com").Displayed[0]
	if len(dave.Open.Content.Paragraphs) != 3 {
		t.Errorf("dave 打开快照应有 原始+A+D 三段，实际 %d: %+v", len(dave.Open.Content.Paragraphs), dave.Open.Content.Paragraphs)
	}
	for _, want := range []string{"原始段0：母版内容。", "父批注A（首次转投前）", "X-Branch-A: A1",
		"戴夫分支批注D", "X-Branch-D: D1", "X-Original: v1"} {
		if !strings.Contains(dave.Display, want) {
			t.Errorf("dave 展示应包含 %q:\n%s", want, dave.Display)
		}
	}
	for _, banned := range []string{"父批注B（首次转投后）", "env-bcc@example.com"} {
		if strings.Contains(dave.Display, banned) {
			t.Errorf("dave 展示不应包含 %q（转投后父副本新增内容/信封BCC）:\n%s", banned, dave.Display)
		}
	}
	db := basisEventSet(dave.Basis)
	for _, eid := range []string{"e-fwd-dave", "e-anno-a1", "e-anno-dave", "e-open-dave"} {
		if !db[eid] {
			t.Errorf("dave 依据链缺少 %s: %v", eid, db)
		}
	}
	if dave.Recall != nil {
		t.Errorf("父副本撤回不应传递给转投子副本，dave.Recall=%+v", dave.Recall)
	}
	if daveCopy := copyByRef(t, rep, "dave"); len(daveCopy.Recalls) != 0 {
		t.Errorf("dave 副本不应有撤回记录: %+v", daveCopy.Recalls)
	}

	erin := rep.Ledger("erin@example.com").Displayed[0]
	if len(erin.Open.Content.Paragraphs) != 3 {
		t.Errorf("erin 快照应有 原始+A+B 三段，实际 %d", len(erin.Open.Content.Paragraphs))
	}
	if !strings.Contains(erin.Display, "父批注A（首次转投前）") || !strings.Contains(erin.Display, "父批注B（首次转投后）") {
		t.Errorf("erin 在第二次转投，应继承 A 与 B:\n%s", erin.Display)
	}
	if strings.Contains(erin.Display, "戴夫分支批注D") || strings.Contains(erin.Display, "X-Branch-D") {
		t.Errorf("dave 专属批注不应跨分支流入 erin:\n%s", erin.Display)
	}

	aliceLedger := rep.Ledger("alice@example.com")
	aliceView := aliceLedger.Displayed[0]
	if !strings.Contains(aliceView.Display, "父批注A") || !strings.Contains(aliceView.Display, "父批注B") {
		t.Errorf("父副本 alice 打开时应看到 A+B:\n%s", aliceView.Display)
	}
	if strings.Contains(aliceView.Display, "戴夫分支批注D") {
		t.Error("子分支批注不应反向影响父副本")
	}
	if aliceView.Recall == nil || aliceView.Recall.Effective || aliceView.Recall.Reason != "already-opened" {
		t.Errorf("alice 先打开后撤回，回执应不生效: %+v", aliceView.Recall)
	}
	if aliceView.Recall.ReceiptID != "RECALL-RCPT-010" {
		t.Errorf("默认回执号应按序号生成，实际 %q", aliceView.Recall.ReceiptID)
	}
}

// ---------- 5. 撤回边界：生效撤回后再打开、多次打开多版本 ----------

func TestOpenAfterEffectiveRecallIsNotDisplayProof(t *testing.T) {
	sc := mailreplay.Scenario{
		Notice: mailreplay.Notice{Subject: "撤回边界", Paragraphs: []string{"正文"}, To: []string{"u@x"}},
		Events: []mailreplay.Event{
			{ID: "d1", Kind: mailreplay.KindDeliver, Deliver: &mailreplay.DeliverSpec{Ref: "c1", Mailbox: "u@x"}},
			{ID: "r1", Kind: mailreplay.KindRecall, Recall: &mailreplay.RecallSpec{Ref: "c1", ReceiptID: "RC-1"}},
			{ID: "o1", Kind: mailreplay.KindOpen, Open: &mailreplay.OpenSpec{Ref: "c1"}},
		},
	}
	rep := replayAllOK(t, sc)
	led := rep.Ledger("u@x")
	if len(led.Displayed) != 0 {
		t.Fatalf("生效撤回后的打开不能证明展示，却出现 %d 条展示", len(led.Displayed))
	}
	if len(led.Arrived) != 1 {
		t.Fatalf("应有 1 条到达记录")
	}
	av := led.Arrived[0]
	if av.Status != mailreplay.ArrivalRecalled || av.Recall == nil || !av.Recall.Effective || av.Recall.ReceiptID != "RC-1" {
		t.Errorf("撤回状态错误: %+v", av)
	}
	if len(av.OpenAttempts) != 1 || av.OpenAttempts[0].EventID != "o1" {
		t.Errorf("应记录撤回后的打开尝试: %+v", av.OpenAttempts)
	}
	if ae := appliedEvent(rep, "r1"); ae.Receipt == nil || !ae.Receipt.Effective {
		t.Errorf("r1 回执应生效: %+v", ae.Receipt)
	}
}

func TestMultipleOpensProveDistinctVersions(t *testing.T) {
	sc := mailreplay.Scenario{
		Notice: mailreplay.Notice{Subject: "多次打开", Paragraphs: []string{"初版正文"}, To: []string{"alice@x"}},
		Events: []mailreplay.Event{
			{ID: "d1", Kind: mailreplay.KindDeliver, Deliver: &mailreplay.DeliverSpec{Ref: "c1", Mailbox: "alice@x"}},
			{ID: "o1", Kind: mailreplay.KindOpen, Open: &mailreplay.OpenSpec{Ref: "c1"}},
			{ID: "a1", Kind: mailreplay.KindAnnotate, Annotate: &mailreplay.AnnotateSpec{
				TargetRef: "c1", Annotation: mailreplay.Annotation{ID: "note-later", Text: "后续追加批注"},
			}},
			{ID: "o2", Kind: mailreplay.KindOpen, Open: &mailreplay.OpenSpec{Ref: "c1"}},
		},
	}
	rep := replayAllOK(t, sc)
	led := rep.Ledger("alice@x")
	if len(led.Displayed) != 2 {
		t.Fatalf("两次打开应产生两个已展示版本，实际 %d", len(led.Displayed))
	}
	if led.Displayed[0].Open.EventID != "o1" || strings.Contains(led.Displayed[0].Display, "后续追加批注") {
		t.Errorf("第一次打开应封存无批注版本: %+v", led.Displayed[0].Open)
	}
	if led.Displayed[1].Open.EventID != "o2" || !strings.Contains(led.Displayed[1].Display, "后续追加批注") {
		t.Errorf("第二次打开应封存含批注版本: %+v", led.Displayed[1].Open)
	}
	if led.Displayed[0].CopyID != led.Displayed[1].CopyID {
		t.Error("同一副本的多次打开共享 CopyID")
	}
}

// ---------- 6. 同一邮箱三次出现 ----------

func TestSameMailboxThreeOccurrencesIndependentCopies(t *testing.T) {
	sc := mailreplay.Scenario{
		Notice: mailreplay.Notice{Subject: "同邮箱多副本", Paragraphs: []string{"p"}, To: []string{"alice@x"}},
		Events: []mailreplay.Event{
			{ID: "d-direct", Kind: mailreplay.KindDeliver, Deliver: &mailreplay.DeliverSpec{Ref: "a-direct", Mailbox: "alice@x"}},
			{ID: "d-group", Kind: mailreplay.KindDeliver, Deliver: &mailreplay.DeliverSpec{Ref: "g", Mailbox: "team@x"}},
			{ID: "e-expand", Kind: mailreplay.KindExpand, Expand: &mailreplay.ExpandSpec{
				SourceRef: "g", Members: []mailreplay.ExpandMember{{Ref: "a-group", Mailbox: "alice@x"}},
			}},
			{ID: "e-fwd", Kind: mailreplay.KindForward, Forward: &mailreplay.ForwardSpec{
				SourceRef: "a-direct", Targets: []mailreplay.ForwardTarget{{Ref: "a-fwd", Mailbox: "alice@x"}},
			}},
			{ID: "o-direct", Kind: mailreplay.KindOpen, Open: &mailreplay.OpenSpec{Ref: "a-direct"}},
			{ID: "o-group", Kind: mailreplay.KindOpen, Open: &mailreplay.OpenSpec{Ref: "a-group"}},
			{ID: "o-fwd", Kind: mailreplay.KindOpen, Open: &mailreplay.OpenSpec{Ref: "a-fwd"}},
		},
	}
	rep := replayAllOK(t, sc)
	alice := rep.Ledger("alice@x")
	if len(alice.Displayed) != 3 {
		t.Fatalf("alice 三次出现应各有一条展示，实际 %d", len(alice.Displayed))
	}
	ids := map[string]bool{}
	openEvents := map[string]bool{}
	for _, dv := range alice.Displayed {
		if ids[dv.CopyID] {
			t.Errorf("副本编号重复: %s", dv.CopyID)
		}
		ids[dv.CopyID] = true
		openEvents[dv.Open.EventID] = true
	}
	for _, want := range []string{"COPY-0001", "COPY-0003", "COPY-0004"} {
		if !ids[want] {
			t.Errorf("alice 台账缺少副本 %s；现有 %v", want, ids)
		}
	}
	for _, want := range []string{"o-direct", "o-group", "o-fwd"} {
		if !openEvents[want] {
			t.Errorf("缺少打开事件 %s", want)
		}
	}
	if rep.Ledger("team@x") == nil || len(rep.Ledger("team@x").Arrived) != 1 {
		t.Error("组别名 team@x 应有独立的到达台账")
	}
}

// ---------- 7. Builder 与初始投递辅助 ----------

func TestBuilderSeedInitial(t *testing.T) {
	notice := mailreplay.Notice{
		Subject: "Builder 场景", Paragraphs: []string{"正文"},
		To: []string{"a@x", "b@x"}, BCC: []string{"c-bcc@x"},
	}
	sc := mailreplay.NewBuilder(notice).
		Named("builder").
		SeedInitial().
		Open("o-a", "seed-to-copy-1").
		Scenario()

	if len(sc.Events) != 4 { // 2 To + 1 BCC + 1 open
		t.Fatalf("事件数=%d, want 4", len(sc.Events))
	}
	rep := replayAllOK(t, sc)
	if rep.Name != "builder" {
		t.Errorf("报告场景名=%q", rep.Name)
	}
	a := rep.Ledger("a@x")
	if len(a.Displayed) != 1 || a.Displayed[0].Open.EventID != "o-a" {
		t.Fatalf("seed 副本 a 应被打开: %+v", a)
	}
	b := rep.Ledger("b@x")
	if len(b.Arrived) != 1 {
		t.Errorf("b 应仅到达: %+v", b)
	}
	c := rep.Ledger("c-bcc@x")
	if len(c.Arrived) != 1 || strings.Contains(c.Arrived[0].Display, "c-bcc@x") {
		t.Fatalf("BCC 种子副本台账/渲染错误: %+v", c)
	}

	seedEvents := mailreplay.InitialDeliveryEvents(notice)
	if len(seedEvents) != 3 || seedEvents[2].ID != "seed-bcc-1" {
		t.Errorf("InitialDeliveryEvents 生成错误: %+v", seedEvents)
	}
}

// ---------- 8. 输入错误定位 ----------

func TestReplayValidationErrors(t *testing.T) {
	goodNotice := mailreplay.Notice{Subject: "S", Paragraphs: []string{"p"}, To: []string{"a@x"}}

	cases := []struct {
		name      string
		sc        mailreplay.Scenario
		wantEvent string
	}{
		{
			name: "unknown kind",
			sc: mailreplay.Scenario{Notice: goodNotice, Events: []mailreplay.Event{
				{ID: "e1", Kind: "hack"},
			}},
			wantEvent: "e1",
		},
		{
			name: "open missing ref",
			sc: mailreplay.Scenario{Notice: goodNotice, Events: []mailreplay.Event{
				{ID: "e1", Kind: mailreplay.KindOpen, Open: &mailreplay.OpenSpec{Ref: "nope"}},
			}},
			wantEvent: "e1",
		},
		{
			name: "duplicate copy ref",
			sc: mailreplay.Scenario{Notice: goodNotice, Events: []mailreplay.Event{
				{ID: "e1", Kind: mailreplay.KindDeliver, Deliver: &mailreplay.DeliverSpec{Ref: "r1", Mailbox: "a@x"}},
				{ID: "e2", Kind: mailreplay.KindDeliver, Deliver: &mailreplay.DeliverSpec{Ref: "r1", Mailbox: "b@x"}},
			}},
			wantEvent: "e2",
		},
		{
			name: "duplicate event id",
			sc: mailreplay.Scenario{Notice: goodNotice, Events: []mailreplay.Event{
				{ID: "dup", Kind: mailreplay.KindDeliver, Deliver: &mailreplay.DeliverSpec{Ref: "r1", Mailbox: "a@x"}},
				{ID: "dup", Kind: mailreplay.KindDeliver, Deliver: &mailreplay.DeliverSpec{Ref: "r2", Mailbox: "b@x"}},
			}},
			wantEvent: "dup",
		},
		{
			name: "expand missing source",
			sc: mailreplay.Scenario{Notice: goodNotice, Events: []mailreplay.Event{
				{ID: "e1", Kind: mailreplay.KindExpand, Expand: &mailreplay.ExpandSpec{
					SourceRef: "ghost", Members: []mailreplay.ExpandMember{{Ref: "m", Mailbox: "m@x"}},
				}},
			}},
			wantEvent: "e1",
		},
		{
			name: "annotate missing id",
			sc: mailreplay.Scenario{Notice: goodNotice, Events: []mailreplay.Event{
				{ID: "e1", Kind: mailreplay.KindDeliver, Deliver: &mailreplay.DeliverSpec{Ref: "r1", Mailbox: "a@x"}},
				{ID: "e2", Kind: mailreplay.KindAnnotate, Annotate: &mailreplay.AnnotateSpec{
					TargetRef: "r1", Annotation: mailreplay.Annotation{Text: "x"},
				}},
			}},
			wantEvent: "e2",
		},
		{
			name: "forward empty targets",
			sc: mailreplay.Scenario{Notice: goodNotice, Events: []mailreplay.Event{
				{ID: "e1", Kind: mailreplay.KindDeliver, Deliver: &mailreplay.DeliverSpec{Ref: "r1", Mailbox: "a@x"}},
				{ID: "e2", Kind: mailreplay.KindForward, Forward: &mailreplay.ForwardSpec{SourceRef: "r1"}},
			}},
			wantEvent: "e2",
		},
		{
			name: "missing spec",
			sc: mailreplay.Scenario{Notice: goodNotice, Events: []mailreplay.Event{
				{ID: "e1", Kind: mailreplay.KindDeliver},
			}},
			wantEvent: "e1",
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := mailreplay.ReplayAll(tc.sc)
			if err == nil {
				t.Fatal("期望错误但 Replay 成功")
			}
			var re *mailreplay.ReplayError
			if !errors.As(err, &re) {
				t.Fatalf("错误应为 *ReplayError，实际 %T: %v", err, err)
			}
			if re.EventID != tc.wantEvent {
				t.Errorf("ReplayError.EventID=%q, want %q；err=%v", re.EventID, tc.wantEvent, err)
			}
			if re.Seq < 1 {
				t.Errorf("ReplayError.Seq 应 >=1，实际 %d", re.Seq)
			}
		})
	}
}

// ---------- 9. 快照隔离：报告中的内容修改不影响引擎/其他副本 ----------

func TestReportSnapshotsAreIndependent(t *testing.T) {
	sc := forwardScenario()
	rep1 := replayAllOK(t, sc)
	dave := rep1.Ledger("dave@example.com").Displayed[0]
	before := dave.Display
	// 篡改返回报告中的快照与渲染字符串，不应影响第二次重放结果。
	dave.Open.Content.Subject = "TAMPERED"
	dave.Display = "TAMPERED"
	rep2 := replayAllOK(t, sc)
	dave2 := rep2.Ledger("dave@example.com").Displayed[0]
	if dave2.Display != before {
		t.Fatalf("重放结果受上次返回对象篡改影响:\nbefore=%q\nafter=%q", before, dave2.Display)
	}
	if dave2.Open.Content.Subject != "转投继承测试" {
		t.Fatalf("打开快照被污染: %q", dave2.Open.Content.Subject)
	}
}
