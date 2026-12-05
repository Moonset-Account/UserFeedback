package mailreplay

import (
	"fmt"
	"strings"
)

// FormatReport 把重放台账格式化为律师可阅读的纯文本保全报告。
// 结构化数据以 Report 的 JSON 字段为准；本函数只做确定性文本呈现。
func FormatReport(rep *Report) string {
	var b strings.Builder
	b.WriteString("===== 邮件保全重放报告 =====\n")
	if rep.Name != "" {
		fmt.Fprintf(&b, "场景：%s\n", rep.Name)
	}
	fmt.Fprintf(&b, "原始标题：%s\n", rep.NoticeSubject)
	fmt.Fprintf(&b, "截止点：%s\n", rep.Cutoff.Description)
	fmt.Fprintf(&b, "已应用事件：%d；副本总数：%d；涉及邮箱：%s\n",
		len(rep.Events), len(rep.Copies), strings.Join(rep.Mailboxes, ", "))

	for _, mb := range rep.Mailboxes {
		led := rep.Ledgers[mb]
		if led == nil {
			continue
		}
		fmt.Fprintf(&b, "\n----- 邮箱 %s -----\n", mb)

		for i, dv := range led.Displayed {
			fmt.Fprintf(&b, "[已展示 #%d] 副本 %s（树上 Ref=%s）\n", i+1, dv.CopyID, dv.Ref)
			fmt.Fprintf(&b, "  展示依据事件：%s（序号 %d，打开标签=%q）\n", dv.Open.EventID, dv.Open.Seq, dv.Open.At)
			if dv.Recall != nil {
				fmt.Fprintf(&b, "  后续撤回回执：%s 生效=%v 判定=%s\n",
					dv.Recall.ReceiptID, dv.Recall.Effective, dv.Recall.Reason)
			}
			b.WriteString("  实际展示内容（已剥离信封密送地址）：\n")
			for _, line := range strings.Split(dv.Display, "\n") {
				fmt.Fprintf(&b, "    %s\n", line)
			}
			writeBasis(&b, dv.Basis)
		}

		for i, av := range led.Arrived {
			fmt.Fprintf(&b, "[只证实到达 #%d] 副本 %s（树上 Ref=%s）状态=%s\n", i+1, av.CopyID, av.Ref, av.Status)
			fmt.Fprintf(&b, "  到达依据事件：%s（序号 %d）\n", av.Arrival.EventID, av.Arrival.Seq)
			if av.Recall != nil {
				fmt.Fprintf(&b, "  撤回回执：%s 生效=%v 判定=%s\n",
					av.Recall.ReceiptID, av.Recall.Effective, av.Recall.Reason)
			}
			if len(av.OpenAttempts) > 0 {
				fmt.Fprintf(&b, "  未成立的打开尝试：%d 次\n", len(av.OpenAttempts))
			}
			b.WriteString("  到达版本内容（渲染，已剥离信封密送地址）：\n")
			for _, line := range strings.Split(av.Display, "\n") {
				fmt.Fprintf(&b, "    %s\n", line)
			}
			writeBasis(&b, av.Basis)
		}

		if len(led.Displayed) == 0 && len(led.Arrived) == 0 {
			b.WriteString("  （该邮箱在截止前缀内无副本）\n")
		}
	}
	return b.String()
}

func writeBasis(b *strings.Builder, basis []Evidence) {
	if len(basis) == 0 {
		return
	}
	b.WriteString("  依据链：\n")
	for _, e := range basis {
		loc := e.EventID
		switch {
		case e.Seq > 0 && loc != "":
			loc = fmt.Sprintf("%s#%d", e.EventID, e.Seq)
		case e.Seq > 0:
			loc = fmt.Sprintf("seq-%d", e.Seq)
		case loc == "":
			loc = "-"
		}
		fmt.Fprintf(b, "    - [%s] %s :: %s\n", e.Kind, loc, e.Detail)
	}
}
