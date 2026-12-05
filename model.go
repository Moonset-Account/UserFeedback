// Package mailreplay 是一个确定性的邮件通知保全与重放库。
//
// 它读入原始通知（标题、有序正文段、收件人 To、仅存在于投递信封中的
// 密送人 BCC），再按给定投递树的有序事件流应用：
//
//   - 扩组（expand）：组别名副本展开为多个成员副本；
//   - 转投（forward）：子副本只继承父副本在转投时刻“当时可见”的信头与正文快照；
//   - 分支专属批注（annotate）：批注追加到目标分支根副本，并沿扩组边覆盖同分支
//     已存在成员；传播在转投边处截断（转投子副本仅以创建时快照继承），
//     之后新生的分支副本通过快照继承；
//   - 打开/展示（open）：封存打开瞬间的内容版本；
//   - 撤回回执（recall）：仅在该副本首次打开之前生效，兄弟副本不受影响。
//
// 同一邮箱在树上可出现任意多次，每份副本由引擎分配独立的 CopyID。
// 以某个截止事件（或序号/末尾）重放前缀后，Report 按规范化邮箱给出：
//
//   - Ledger.Displayed：能证明已展示的版本（每次打开一条，附打开事件与内容快照）；
//   - Ledger.Arrived：只证实到达的版本（每份无已证明打开的副本一条，附到达依据与撤回状态）。
//
// 通过 Render 产生展示文本时，信封密送地址不会被输出：Bcc 类信头被丢弃，
// 仅在信封出现的 BCC 地址会从信头值中脱敏。
//
// 本库只使用 Go 标准库，不发起任何网络访问。
package mailreplay

// Kind 标识投递树事件的类型。
type Kind string

const (
	// KindDeliver 创建一份原始通知副本（直接投递到某个邮箱，邮箱也可以是组别名）。
	KindDeliver Kind = "deliver"
	// KindExpand 扩组：把一个组副本展开为若干成员副本，成员继承组副本当时可见内容。
	KindExpand Kind = "expand"
	// KindForward 转投：把一个副本转投给一个或多个新邮箱，子副本快照继承父副本当时可见的信头与正文。
	KindForward Kind = "forward"
	// KindAnnotate 分支专属批注：向目标分支追加批注正文段和/或批注信头。
	KindAnnotate Kind = "annotate"
	// KindOpen 副本被打开（展示），封存当时的内容版本。
	KindOpen Kind = "open"
	// KindRecall 撤回请求及其回执（回执有效性由打开先后决定）。
	KindRecall Kind = "recall"
)

const (
	// ParaOriginal 原始正文段。
	ParaOriginal = "original"
	// ParaAnnotation 分支批注追加段。
	ParaAnnotation = "annotation"
)

const (
	// ArrivalOnly 副本已到达，但截止前没有可证明的展示。
	ArrivalOnly = "arrived"
	// ArrivalRecalled 撤回在首次打开前生效，副本被撤回，不构成展示。
	ArrivalRecalled = "recalled-before-open"
)

// Notice 是读入的原始通知。BCC 仅属于投递信封，不会进入可展示内容。
type Notice struct {
	// Subject 原始标题。
	Subject string
	// From 可选发件人；非空时作为 From 信头进入可见内容。
	From string
	// Headers 原始信头（有序，可选）。注意：键为 Bcc/Blind-Carbon-Copy 的信头
	// 属于信封密送痕迹，Render 时会被丢弃。
	Headers []Header
	// Paragraphs 原始正文段，按顺序保存。
	Paragraphs []string
	// To 收件人邮箱列表（进入 To 信头，属于可见收件人）。
	To []string
	// BCC 密送人邮箱列表（仅投递信封出现，渲染展示内容时必须去除）。
	BCC []string
}

// Header 是一个有序信头键值对。
type Header struct {
	Key   string `json:"key"`
	Value string `json:"value"`
}

// Paragraph 是内容中的一个正文段。
type Paragraph struct {
	// Text 段文本。
	Text string `json:"text"`
	// Kind 为 ParaOriginal 或 ParaAnnotation。
	Kind string `json:"kind"`
	// AnnotationID 批注编号（仅批注段）。
	AnnotationID string `json:"annotationId,omitempty"`
	// EventID 产生该段的事件 ID（批注段）。
	EventID string `json:"eventId,omitempty"`
	// Seq 产生该段的事件序号（1 基）。
	Seq int `json:"seq,omitempty"`
}

// Content 是一份副本在某一时刻可见的信头与正文快照。
type Content struct {
	Subject    string      `json:"subject"`
	Headers    []Header    `json:"headers"`
	Paragraphs []Paragraph `json:"paragraphs"`
}

// Event 是投递树上的一个有序操作。事件在 Scenario.Events 中的切片顺序
// 就是时间顺序（序号为位置 +1）；Event.ID 是稳定的截止句柄，留空时
// 引擎分配 event-001 形式的 ID。
type Event struct {
	// ID 事件稳定标识，用于 AtEvent 截止与证据引用；同一 Scenario 内唯一。
	ID string `json:"id"`
	// Note 可选人类可读说明，不参与重放。
	Note string `json:"note,omitempty"`
	// Kind 事件类型。
	Kind Kind `json:"kind"`

	Deliver  *DeliverSpec  `json:"deliver,omitempty"`
	Expand   *ExpandSpec   `json:"expand,omitempty"`
	Forward  *ForwardSpec  `json:"forward,omitempty"`
	Annotate *AnnotateSpec `json:"annotate,omitempty"`
	Open     *OpenSpec     `json:"open,omitempty"`
	Recall   *RecallSpec   `json:"recall,omitempty"`
}

// DeliverSpec 直接投递一份原始通知副本。
type DeliverSpec struct {
	// Ref 该副本在树上的稳定出现编号（同一邮箱多次出现时 Ref 必须不同）。
	Ref string `json:"ref"`
	// Mailbox 投递邮箱；可以是组别名。
	Mailbox string `json:"mailbox"`
}

// ExpandSpec 扩组操作。SourceRef 是被展开的组副本；每个 Member 产生一份独立副本。
type ExpandSpec struct {
	SourceRef string         `json:"sourceRef"`
	Members   []ExpandMember `json:"members"`
}

// ExpandMember 扩组后的一个成员副本。
type ExpandMember struct {
	Ref     string `json:"ref"`
	Mailbox string `json:"mailbox"`
}

// ForwardSpec 转投操作。SourceRef 是父副本；每个 Target 产生一份子副本，
// 子副本只继承父副本在本事件发生时可见的 Content 快照。
type ForwardSpec struct {
	SourceRef string          `json:"sourceRef"`
	Targets   []ForwardTarget `json:"targets"`
}

// ForwardTarget 转投的一个目标副本。
type ForwardTarget struct {
	Ref     string `json:"ref"`
	Mailbox string `json:"mailbox"`
}

// AnnotateSpec 分支专属批注。TargetRef 为分支根副本的 Ref；批注追加到
// 该副本，以及重放到此刻为止沿“扩组边”可达的同分支成员副本。
// 传播不越过“转投边”：转投子副本只在创建时快照继承父副本当时内容，
// 之后父侧批注不会流入；转投分支需要自己的批注时直接以该子副本为 TargetRef。
// 批注之后才在分支上新建的副本（无论扩组还是转投）通过创建时的快照继承已追加批注。
type AnnotateSpec struct {
	TargetRef  string     `json:"targetRef"`
	Annotation Annotation `json:"annotation"`
}

// Annotation 一条分支批注：至少提供 Text 或 Header 之一。
type Annotation struct {
	// ID 批注稳定编号，用于去重与证据引用。
	ID string `json:"id"`
	// Text 批注正文，作为追加正文段；为空则只加信头。
	Text string `json:"text,omitempty"`
	// Header 可选批注信头（如 X-Branch-Note），追加到可见信头。
	Header *Header `json:"header,omitempty"`
}

// OpenSpec 记录一份副本被打开/展示。
type OpenSpec struct {
	Ref string `json:"ref"`
	// At 可选的外部时间标签，仅作记录，不参与排序。
	At string `json:"at,omitempty"`
}

// RecallSpec 撤回请求。回执有效性由该副本是否已有更早的打开事件决定。
type RecallSpec struct {
	Ref string `json:"ref"`
	// Reason 撤回原因，仅记录。
	Reason string `json:"reason,omitempty"`
	// ReceiptID 可选回执编号；为空时引擎按序号生成 RECALL-RCPT-NNN。
	ReceiptID string `json:"receiptId,omitempty"`
	// At 可选外部时间标签。
	At string `json:"at,omitempty"`
}

// Scenario 是一次完整的本地合成重放输入：原始通知 + 有序投递树事件。
type Scenario struct {
	// Name 可选场景名，仅用于报告标识。
	Name   string  `json:"name,omitempty"`
	Notice Notice  `json:"notice"`
	Events []Event `json:"events"`
}

// Cutoff 指定重放截止点；零值等价于 AtEnd。
type Cutoff struct {
	// EventID 截止事件 ID（包含该事件）；优先级高于 Seq。
	EventID string
	// Seq 1 基事件序号截止（包含该序号）。
	Seq int
	// End 重放全部事件。
	End bool
}

// AtEvent 构造“截止到指定事件（含）”的 Cutoff。
func AtEvent(eventID string) Cutoff { return Cutoff{EventID: eventID} }

// AtSeq 构造“截止到第 seq 个事件（含，1 基）”的 Cutoff。
func AtSeq(seq int) Cutoff { return Cutoff{Seq: seq} }

// AtEnd 构造“重放全部事件”的 Cutoff。
func AtEnd() Cutoff { return Cutoff{End: true} }

// Evidence 是一条可审计依据，指向某个事件或副本。
type Evidence struct {
	// Kind 证据种类：deliver/expand/forward/annotate/open/recall/inheritance。
	Kind string `json:"kind"`
	// EventID 来源事件 ID。
	EventID string `json:"eventId,omitempty"`
	// Seq 来源事件序号（1 基）。
	Seq int `json:"seq,omitempty"`
	// Ref 树上副本稳定 Ref。
	Ref string `json:"ref,omitempty"`
	// CopyID 引擎分配的独立副本编号。
	CopyID string `json:"copyId,omitempty"`
	// Detail 人类可读依据说明。
	Detail string `json:"detail,omitempty"`
}

// OpenRecord 是一次打开/展示记录，封存打开瞬间的内容快照。
type OpenRecord struct {
	EventID string  `json:"eventId"`
	Seq     int     `json:"seq"`
	At      string  `json:"at,omitempty"`
	Content Content `json:"content"`
}

// RecallOutcome 是一张撤回回执及其效力判定。
type RecallOutcome struct {
	EventID   string `json:"eventId"`
	Seq       int    `json:"seq"`
	At        string `json:"at,omitempty"`
	ReceiptID string `json:"receiptId"`
	// Effective 撤回是否生效（仅在首次打开前生效）。
	Effective bool `json:"effective"`
	// Reason 判定原因：recalled-before-open / already-opened。
	Reason string `json:"reason"`
}

// AppliedEvent 是重放过程中每个事件的处理结果（审计轨迹）。
type AppliedEvent struct {
	Seq     int            `json:"seq"`
	EventID string         `json:"eventId"`
	Kind    Kind           `json:"kind"`
	OK      bool           `json:"ok"`
	Message string         `json:"message"`
	CopyIDs []string       `json:"copyIds,omitempty"`
	Receipt *RecallOutcome `json:"receipt,omitempty"`
}

// CopyView 是一份副本在截止重放后的完整状态视图。
type CopyView struct {
	CopyID          string          `json:"copyId"`
	Ref             string          `json:"ref"`
	Mailbox         string          `json:"mailbox"`
	ParentRef       string          `json:"parentRef,omitempty"`
	ParentCopyID    string          `json:"parentCopyId,omitempty"`
	Born            Evidence        `json:"born"`
	BirthContent    Content         `json:"birthContent"`
	Content         Content         `json:"content"`
	Opens           []OpenRecord    `json:"opens"`
	Recalls         []RecallOutcome `json:"recalls"`
	EffectiveRecall *RecallOutcome  `json:"effectiveRecall,omitempty"`
}

// CutoffView 回显本次重放的截止点。
type CutoffView struct {
	Mode        string `json:"mode"` // end / event / seq
	EventID     string `json:"eventId,omitempty"`
	Seq         int    `json:"seq,omitempty"`
	Description string `json:"description"`
}

// DisplayedVersion 是一条“能证明已展示”的版本：对应一次已证明有效的打开。
type DisplayedVersion struct {
	// CopyID 副本独立编号。
	CopyID string `json:"copyId"`
	// Ref 树上稳定出现编号。
	Ref string `json:"ref"`
	// Mailbox 该副本所属邮箱（规范化小写）。
	Mailbox string `json:"mailbox"`
	// Open 打开记录，其 Content 即打开瞬间实际可见的版本快照。
	Open OpenRecord `json:"open"`
	// Display 按展示规则渲染后的文本（已去除信封密送地址）。
	Display string `json:"display"`
	// Recall 若该副本在此次打开之后存在撤回回执，附上该回执（通常为不生效）。
	Recall *RecallOutcome `json:"recall,omitempty"`
	// Basis 证明该版本确已展示的依据链。
	Basis []Evidence `json:"basis"`
}

// ArrivedVersion 是一条“只证实到达”的版本：副本已创建但截止前没有可证明的打开。
type ArrivedVersion struct {
	CopyID  string `json:"copyId"`
	Ref     string `json:"ref"`
	Mailbox string `json:"mailbox"`
	// Status ArrivalOnly 或 ArrivalRecalled。
	Status string `json:"status"`
	// Arrival 到达事件依据。
	Arrival Evidence `json:"arrival"`
	// Content 到达时刻封存的版本快照（转投/扩组时为继承到的父副本当时快照）。
	Content Content `json:"content"`
	// Display 到达版本的展示渲染文本（同样去除信封密送地址）。
	Display string `json:"display"`
	// Recall 撤回回执（撤回先于打开时 Effective=true）。
	Recall *RecallOutcome `json:"recall,omitempty"`
	// OpenAttempts 截止前出现过但不能证明展示的打开事件（例如撤回生效后的打开）。
	OpenAttempts []Evidence `json:"openAttempts,omitempty"`
	// Trail 到达之后、截止之前作用于该副本的其他事件依据（批注、撤回等）。
	Trail []Evidence `json:"trail,omitempty"`
	// Basis 分类与版本依据链。
	Basis []Evidence `json:"basis"`
}

// Ledger 是按邮箱汇总的保全台账。
type Ledger struct {
	Mailbox   string             `json:"mailbox"`
	Displayed []DisplayedVersion `json:"displayed"`
	Arrived   []ArrivedVersion   `json:"arrived"`
}

// Report 是一次截止重放的完整结果。
type Report struct {
	Name          string         `json:"name,omitempty"`
	NoticeSubject string         `json:"noticeSubject"`
	Cutoff        CutoffView     `json:"cutoff"`
	Events        []AppliedEvent `json:"events"`
	Copies        []CopyView     `json:"copies"`
	// Mailboxes 出现过的全部规范化邮箱，按字典序。
	Mailboxes []string `json:"mailboxes"`
	// Ledgers 按规范化邮箱索引的台账；可用 Report.Ledger 查询。
	Ledgers map[string]*Ledger `json:"ledgers"`
}

// Ledger 返回指定邮箱的台账（邮箱会先规范化）；不存在时返回 nil。
func (r *Report) Ledger(mailbox string) *Ledger {
	if r == nil || r.Ledgers == nil {
		return nil
	}
	return r.Ledgers[NormalizeMailbox(mailbox)]
}

// ReplayError 表示场景输入或重放过程中的可定位错误。
type ReplayError struct {
	EventID string
	Seq     int
	Op      string
	Err     error
}

func (e *ReplayError) Error() string {
	if e.EventID != "" {
		return "mailreplay: event " + e.EventID + " (seq " + itoa(e.Seq) + ") " + e.Op + ": " + e.Err.Error()
	}
	return "mailreplay: " + e.Op + ": " + e.Err.Error()
}

// Unwrap 支持 errors.Is/As。
func (e *ReplayError) Unwrap() error { return e.Err }

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	neg := n < 0
	if neg {
		n = -n
	}
	var buf [20]byte
	i := len(buf)
	for n > 0 {
		i--
		buf[i] = byte('0' + n%10)
		n /= 10
	}
	if neg {
		i--
		buf[i] = '-'
	}
	return string(buf[i:])
}
