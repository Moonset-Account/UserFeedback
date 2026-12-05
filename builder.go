package mailreplay

import "fmt"

// Builder 是构造 Scenario 的流式辅助器，便于测试与示例以可读方式搭建投递树。
// 所有方法返回 Builder 自身以便链式调用；事件顺序即调用顺序。
type Builder struct {
	name   string
	notice Notice
	events []Event
}

// NewBuilder 以给定原始通知创建构建器。
func NewBuilder(notice Notice) *Builder {
	return &Builder{notice: notice}
}

// Named 设置场景名（仅用于报告标识）。
func (b *Builder) Named(name string) *Builder {
	b.name = name
	return b
}

// Add 追加一个完整事件。
func (b *Builder) Add(e Event) *Builder {
	b.events = append(b.events, e)
	return b
}

// Deliver 追加一个 deliver 事件。
func (b *Builder) Deliver(id, ref, mailbox string) *Builder {
	return b.Add(Event{ID: id, Kind: KindDeliver, Deliver: &DeliverSpec{Ref: ref, Mailbox: mailbox}})
}

// Expand 追加一个 expand 事件；members 为 (Ref, Mailbox) 列表。
func (b *Builder) Expand(id, sourceRef string, members ...ExpandMember) *Builder {
	return b.Add(Event{ID: id, Kind: KindExpand, Expand: &ExpandSpec{SourceRef: sourceRef, Members: members}})
}

// Forward 追加一个 forward 事件；targets 为 (Ref, Mailbox) 列表。
func (b *Builder) Forward(id, sourceRef string, targets ...ForwardTarget) *Builder {
	return b.Add(Event{ID: id, Kind: KindForward, Forward: &ForwardSpec{SourceRef: sourceRef, Targets: targets}})
}

// Annotate 追加一个分支批注事件。header 可为 nil。
func (b *Builder) Annotate(id, targetRef, annotationID, text string, header *Header) *Builder {
	return b.Add(Event{ID: id, Kind: KindAnnotate, Annotate: &AnnotateSpec{
		TargetRef:  targetRef,
		Annotation: Annotation{ID: annotationID, Text: text, Header: header},
	}})
}

// Open 追加一个打开/展示事件。
func (b *Builder) Open(id, ref string) *Builder {
	return b.Add(Event{ID: id, Kind: KindOpen, Open: &OpenSpec{Ref: ref}})
}

// Recall 追加一个撤回事件（回执编号由引擎按序号生成）。
func (b *Builder) Recall(id, ref, reason string) *Builder {
	return b.Add(Event{ID: id, Kind: KindRecall, Recall: &RecallSpec{Ref: ref, Reason: reason}})
}

// RecallWithReceipt 追加带显式回执编号的撤回事件。
func (b *Builder) RecallWithReceipt(id, ref, reason, receiptID string) *Builder {
	return b.Add(Event{ID: id, Kind: KindRecall, Recall: &RecallSpec{Ref: ref, Reason: reason, ReceiptID: receiptID}})
}

// SeedInitial 按 Notice.To 与 Notice.BCC 追加初始投递事件，
// 事件 ID 形如 seed-to-1 / seed-bcc-1，副本 Ref 形如 seed-to-copy-1。
func (b *Builder) SeedInitial() *Builder {
	b.events = append(b.events, InitialDeliveryEvents(b.notice)...)
	return b
}

// Scenario 返回构建出的场景（事件切片为副本，后续修改构建器不影响已返回场景）。
func (b *Builder) Scenario() Scenario {
	return Scenario{
		Name:   b.name,
		Notice: b.notice,
		Events: append([]Event(nil), b.events...),
	}
}

// InitialDeliveryEvents 把原始通知的 To/BCC 列表展开为有序 deliver 事件。
// 注意：BCC 邮箱同样获得独立副本，但其地址只属于信封，渲染时会被剥离。
func InitialDeliveryEvents(n Notice) []Event {
	events := make([]Event, 0, len(n.To)+len(n.BCC))
	for i, mb := range n.To {
		events = append(events, Event{
			ID:   fmt.Sprintf("seed-to-%d", i+1),
			Kind: KindDeliver,
			Deliver: &DeliverSpec{
				Ref:     fmt.Sprintf("seed-to-copy-%d", i+1),
				Mailbox: mb,
			},
		})
	}
	for i, mb := range n.BCC {
		events = append(events, Event{
			ID:   fmt.Sprintf("seed-bcc-%d", i+1),
			Kind: KindDeliver,
			Deliver: &DeliverSpec{
				Ref:     fmt.Sprintf("seed-bcc-copy-%d", i+1),
				Mailbox: mb,
			},
		})
	}
	return events
}
