package mailreplay

import (
	"fmt"
	"regexp"
	"strings"
)

// emailTokenRe 提取常见邮箱地址形态，用于密送地址识别与脱敏。
var emailTokenRe = regexp.MustCompile(`[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}`)

// bccRedactionMarker 是信封密送地址被去除后的占位标记。
const bccRedactionMarker = "[密送地址已隐藏]"

// NormalizeMailbox 规范化邮箱：去空白并转小写。树上同一邮箱的不同写法
// （大小写、首尾空格）视为同一邮箱，但每份副本仍有独立 CopyID。
func NormalizeMailbox(s string) string {
	return strings.ToLower(strings.TrimSpace(s))
}

// cloneContent 深拷贝内容快照，保证副本之间、快照与实时状态之间互不别名。
func cloneContent(c Content) Content {
	return Content{
		Subject:    c.Subject,
		Headers:    cloneHeaders(c.Headers),
		Paragraphs: cloneParagraphs(c.Paragraphs),
	}
}

func cloneHeaders(in []Header) []Header {
	if len(in) == 0 {
		return nil
	}
	out := make([]Header, len(in))
	copy(out, in)
	return out
}

func cloneParagraphs(in []Paragraph) []Paragraph {
	if len(in) == 0 {
		return nil
	}
	out := make([]Paragraph, len(in))
	copy(out, in)
	return out
}

// OriginalContent 从原始通知构造根内容版本：标题 + From/To 信头 +
// 原始信头 + 原始正文段。Notice.BCC 永远不进入 Content。
func OriginalContent(n Notice) Content {
	headers := make([]Header, 0, len(n.Headers)+2)
	if strings.TrimSpace(n.From) != "" {
		headers = append(headers, Header{Key: "From", Value: strings.TrimSpace(n.From)})
	}
	if len(n.To) > 0 {
		parts := make([]string, 0, len(n.To))
		for _, to := range n.To {
			if m := strings.TrimSpace(to); m != "" {
				parts = append(parts, m)
			}
		}
		if len(parts) > 0 {
			headers = append(headers, Header{Key: "To", Value: strings.Join(parts, ", ")})
		}
	}
	headers = append(headers, n.Headers...)

	paragraphs := make([]Paragraph, 0, len(n.Paragraphs))
	for _, p := range n.Paragraphs {
		paragraphs = append(paragraphs, Paragraph{Text: p, Kind: ParaOriginal})
	}
	return Content{Subject: n.Subject, Headers: headers, Paragraphs: paragraphs}
}

// isBCCHeaderKey 判断信头键是否为密送信头（Bcc / Blind-Carbon-Copy
// 及其去分隔符写法）。这类信头属于投递信封痕迹，展示时整体丢弃。
func isBCCHeaderKey(key string) bool {
	k := strings.ToLower(strings.TrimSpace(key))
	k = strings.ReplaceAll(k, "-", "")
	k = strings.ReplaceAll(k, " ", "")
	k = strings.ReplaceAll(k, "_", "")
	return k == "bcc" || k == "blindcarboncopy"
}

func isRecipientHeaderKey(key string) bool {
	k := strings.ToLower(strings.TrimSpace(key))
	return k == "to" || k == "cc"
}

// envelopeBCCSet 把 Notice.BCC 列表展开为小写地址集合（同时识别
// “姓名 <addr@x>”这类写法中的地址 token）。
func envelopeBCCSet(envelopeBCC []string) map[string]bool {
	set := make(map[string]bool)
	for _, raw := range envelopeBCC {
		for _, addr := range emailTokenRe.FindAllString(raw, -1) {
			set[strings.ToLower(addr)] = true
		}
		if m := NormalizeMailbox(raw); strings.Contains(m, "@") {
			set[m] = true
		}
	}
	return set
}

// Render 把一份内容快照渲染为“收件人当时看到的展示文本”。
//
// 密送剥离规则（题面硬性要求）：
//
//  1. Notice.BCC 只是投递信封数据，引擎从不把它写入 Content，因此正常路径下
//     渲染结果根本不含密送地址；
//  2. 内容中若混入 Bcc/Blind-Carbon-Copy 信头（例如原始抓包导入的信头），
//     该行整体丢弃；
//  3. 若信封密送地址泄漏到其他信头值中，且该地址没有同时出现在 To/Cc
//     可见收件人信头里（即它确实“仅在投递信封中出现”），则将该地址
//     脱敏为 [密送地址已隐藏]；
//  4. 标题与正文段逐字保留，作为展示证据；若某密送地址本身就出现在标题或
//     正文中，说明它并非仅存于信封，不做改动。
func Render(c Content, envelopeBCC []string) string {
	bccSet := envelopeBCCSet(envelopeBCC)

	// To/Cc 中可见的收件人地址：这些地址即使同时在 BCC 列表里，也属于
	// 信头可见收件人，不得剥离。
	visibleRecipients := make(map[string]bool)
	for _, h := range c.Headers {
		if isRecipientHeaderKey(h.Key) {
			for _, addr := range emailTokenRe.FindAllString(h.Value, -1) {
				visibleRecipients[strings.ToLower(addr)] = true
			}
		}
	}

	lines := make([]string, 0, len(c.Headers)+len(c.Paragraphs)+4)
	lines = append(lines, "标题："+c.Subject)
	lines = append(lines, "信头：")
	for _, h := range c.Headers {
		key := strings.TrimSpace(h.Key)
		if key == "" {
			continue
		}
		if isBCCHeaderKey(key) {
			// 密送信头是信封痕迹，不进入展示内容。
			continue
		}
		value := h.Value
		if !isRecipientHeaderKey(key) {
			for addr := range bccSet {
				if visibleRecipients[addr] {
					continue
				}
				value = redactAddress(value, addr)
			}
		}
		lines = append(lines, fmt.Sprintf("  %s: %s", key, value))
	}

	lines = append(lines, "正文：")
	for _, p := range c.Paragraphs {
		if p.Kind == ParaAnnotation {
			tag := p.AnnotationID
			if tag == "" {
				tag = p.EventID
			}
			if tag != "" {
				lines = append(lines, fmt.Sprintf("〔分支批注 %s〕%s", tag, p.Text))
			} else {
				lines = append(lines, "〔分支批注〕"+p.Text)
			}
		} else {
			lines = append(lines, p.Text)
		}
	}
	return strings.Join(lines, "\n")
}

// redactAddress 大小写不敏感地把 s 中的 addr 字面替换为脱敏标记。
func redactAddress(s, addr string) string {
	if addr == "" || !strings.Contains(strings.ToLower(s), strings.ToLower(addr)) {
		return s
	}
	re := regexp.MustCompile("(?i)" + regexp.QuoteMeta(addr))
	return re.ReplaceAllString(s, bccRedactionMarker)
}
