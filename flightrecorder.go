// Package flightrecorder 实现一个小容量飞行记录器（黑匣子）。
//
// 记录器按序接收带字节大小的事件，并在人工或自动触发时保留触发点前后各
// 若干条事件。底层事件存储为一个有容量上限的环形缓冲：写入下一条事件会
// 超出容量时，先逐出不被任何存活窗口保护的最旧事件；若仍不足，则按
// “优先级数值越小优先级越低、同级按触发创建时间最早优先”的顺序整窗撤销
// 触发窗口，每撤销一个窗口都重新计算其余窗口的保护集合，直到腾出空间。
//
// 单条事件自身超过容量上限时不会写入缓冲，而是在全局事件日志中留下一条
// “oversize” 缺口原因；后续任何覆盖该序号的触发窗口都会看到该缺口。
//
// 已被覆盖的早期事件在窗口中表现为带原因的缺口；窗口范围内尚未到达的
// 序号保持 open。多个触发重叠时，同一条底层事件只在缓冲中占一份空间。
//
// Snapshot/Restore 支持把当前完整状态封存后在另一个记录器上恢复，恢复后
// 列出的每个触发范围、可读字节和撤销理由与连续运行完全一致。
package flightrecorder

import (
	"bytes"
	"errors"
	"fmt"
)

// 缺口原因常量。原因字符串是公开 API 的一部分，测试与恢复一致性依赖它们。
const (
	// ReasonOversize 表示该序号的事件单条即超过容量上限，从未进入缓冲。
	ReasonOversize = "oversize: event larger than capacity"
	// ReasonEvicted 表示该事件曾进入缓冲，但在没有任何存活窗口保护时被
	// 环形缓冲逐出过。
	ReasonEvicted = "evicted: overwritten by ring buffer"
)

// 触发窗口状态。
const (
	// StatusOpen 窗口仍有尚未到达的尾部序号。
	StatusOpen = "open"
	// StatusComplete 窗口前后要求的事件都已经到达。
	StatusComplete = "complete"
	// StatusRevoked 窗口因容量压力被整窗撤销。
	StatusRevoked = "revoked"
)

// record 是全局事件日志中的一条记录：要么是仍在缓冲里的事件，要么是
// 已离开缓冲（被逐出或超限未写入）的缺口。
type record struct {
	Seq       int64
	Size      int64
	Data      []byte // 缺口记录为 nil；零字节事件写入后为非 nil 的空切片
	Oversize  bool
	GapReason string // 非空表示该序号当前不是可读事件
}

// trigger 是触发窗口的内部状态。
type trigger struct {
	ID      string
	Anchor  int64 // 触发点事件序号
	Before  int64
	After   int64
	Lo      int64 // 窗口最低序号（含），至少为 1
	Hi      int64 // 窗口最高序号（含）
	Prio    int   // 数值越小，撤销优先级越低（越早被撤销）
	Created int64 // 创建序号，同级触发中先创建者先被撤销

	Revoked      bool
	RevokeReason string
}

// Recorder 是飞行记录器。零值不可用，请使用 New 构造。
type Recorder struct {
	capacity int64
	used     int64

	// records 保存所有曾分配序号的事件/缺口，按序号索引。环形缓冲只在
	// 物理上驱逐 Data，逻辑序号与缺口原因始终保留，以便晚到的触发仍能
	// 如实列出缺口。
	records map[int64]*record

	// store 是当前环形缓冲中可读事件的序号集合。
	store map[int64]struct{}

	triggers []*trigger

	nextSeq     int64 // 下一条事件将分配的序号，从 1 开始
	createdSeq  int64 // 触发创建计数器，用于同级稳定排序
	revokeCount int64 // 撤销计数，写入撤销原因，保证多次撤销可区分
}

// New 创建容量为 capacity 字节的记录器。capacity 为负数时 panic。
func New(capacity int64) *Recorder {
	if capacity < 0 {
		panic(fmt.Sprintf("flightrecorder: capacity must be non-negative, got %d", capacity))
	}
	return &Recorder{
		capacity: capacity,
		records:  make(map[int64]*record),
		store:    make(map[int64]struct{}),
		nextSeq:  1,
	}
}

// Capacity 返回记录器的字节容量上限。
func (r *Recorder) Capacity() int64 { return r.capacity }

// UsedBytes 返回当前环形缓冲中可读事件占用的字节数。
func (r *Recorder) UsedBytes() int64 { return r.used }

// Head 返回下一条事件将分配的序号（即已分配序号的最大值加一；没有任何
// 事件时为 1）。
func (r *Recorder) Head() int64 { return r.nextSeq }

// Ingest 接收一条事件，按到达顺序分配序号并返回该序号。
//
// data 会被复制后保存，调用方之后修改入参切片不会影响记录器。若事件
// 字节大小超过容量上限，该序号不进入环形缓冲，而是保留一条 oversize
// 缺口原因；其余事件照常编号。
func (r *Recorder) Ingest(data []byte) int64 {
	size := int64(len(data))
	seq := r.nextSeq
	r.nextSeq++

	if size > r.capacity {
		// 单条本身超限：不占缓冲空间，留下缺口原因。
		r.records[seq] = &record{
			Seq:       seq,
			Size:      size,
			Oversize:  true,
			GapReason: ReasonOversize,
		}
		return seq
	}

	// 写入会超出容量：先逐出无窗口保护的最旧事件，再整窗撤销，直到
	// 容纳得下。size == 0 时天然不需要腾空间。
	for r.used+size > r.capacity {
		if r.evictOldestUnprotected() {
			continue
		}
		if !r.revokeOneWindow(seq) {
			// 理论上不可达：撤销所有窗口后所有事件都不再受保护。
			panic("flightrecorder: cannot make room for event despite revoking all windows")
		}
	}

	stored := make([]byte, len(data))
	copy(stored, data)
	r.records[seq] = &record{Seq: seq, Size: size, Data: stored}
	r.store[seq] = struct{}{}
	r.used += size
	return seq
}

// evictOldestUnprotected 逐出当前缓冲中序号最小且不受任何存活窗口保护
// 的事件。找到并逐出返回 true；缓冲为空或所有事件都受保护返回 false。
func (r *Recorder) evictOldestUnprotected() bool {
	victim := int64(-1)
	for seq := range r.store {
		if r.isProtected(seq) {
			continue
		}
		if victim == -1 || seq < victim {
			victim = seq
		}
	}
	if victim == -1 {
		return false
	}

	rec := r.records[victim]
	r.used -= rec.Size
	delete(r.store, victim)
	rec.Data = nil
	rec.GapReason = ReasonEvicted
	return true
}

// isProtected 判断序号 seq 是否落在任意未撤销窗口的 [Lo, Hi] 范围内。
func (r *Recorder) isProtected(seq int64) bool {
	for _, t := range r.triggers {
		if t.Revoked {
			continue
		}
		if seq >= t.Lo && seq <= t.Hi {
			return true
		}
	}
	return false
}

// revokeOneWindow 按“低优先级（Prio 数值小）优先、同级最早创建优先”
// 选出一个存活窗口整窗撤销，并记录撤销原因。没有可撤销窗口时返回 false。
// 撤销后由调用方重新计算保护集合（下一轮逐出/撤销自然生效）。
func (r *Recorder) revokeOneWindow(forSeq int64) bool {
	idx := -1
	for i, t := range r.triggers {
		if t.Revoked {
			continue
		}
		if idx == -1 || t.Prio < r.triggers[idx].Prio ||
			(t.Prio == r.triggers[idx].Prio && t.Created < r.triggers[idx].Created) {
			idx = i
		}
	}
	if idx == -1 {
		return false
	}
	t := r.triggers[idx]
	r.revokeCount++
	t.Revoked = true
	t.RevokeReason = fmt.Sprintf(
		"revoked#%d: window %s priority=%d dropped to make room for incoming seq=%d",
		r.revokeCount, t.ID, t.Prio, forSeq)
	return true
}

// AddTrigger 在触发点 anchorSeq 上登记一个触发窗口，保留该事件之前
// before 条、之后 after 条事件（含触发点本身）。
//
// priority 数值越小优先级越低，容量压力下越早被整窗撤销。返回的触发 ID
// 可用于在 TriggerView 中定位该窗口。anchorSeq 必须是已经分配过的序号
// （1 <= anchorSeq < Head），before/after 不能为负，ID 不能为空且不可重复。
func (r *Recorder) AddTrigger(id string, anchorSeq, before, after int64, priority int) error {
	if id == "" {
		return errors.New("flightrecorder: trigger id must not be empty")
	}
	for _, t := range r.triggers {
		if t.ID == id {
			return fmt.Errorf("flightrecorder: trigger id %q already exists", id)
		}
	}
	if anchorSeq < 1 || anchorSeq >= r.nextSeq {
		return fmt.Errorf("flightrecorder: anchor seq %d is out of range [1, %d]", anchorSeq, r.nextSeq-1)
	}
	if before < 0 || after < 0 {
		return errors.New("flightrecorder: before and after must be non-negative")
	}

	lo := anchorSeq - before
	if lo < 1 {
		lo = 1
	}
	hi := anchorSeq + after // 可能超过当前 Head，尾部保持 open

	r.createdSeq++
	t := &trigger{
		ID:      id,
		Anchor:  anchorSeq,
		Before:  before,
		After:   after,
		Lo:      lo,
		Hi:      hi,
		Prio:    priority,
		Created: r.createdSeq,
	}
	r.triggers = append(r.triggers, t)
	return nil
}

// EventView 描述触发窗口范围内单个序号的状态。
type EventView struct {
	Seq       int64
	Size      int64  // 该事件声明的字节大小（缺口同样保留）
	Readable  bool   // 是否可从环形缓冲读到原始字节
	Open      bool   // 是否为尚未到达的序号
	Data      []byte // Readable 时为事件字节的副本，否则为 nil
	GapReason string // 不可读且已到达时的缺口原因；open 时为空
}

// TriggerView 是一个触发窗口的对外视图。
type TriggerView struct {
	ID            string
	Anchor        int64
	Before        int64
	After         int64
	Low           int64 // 窗口最低序号（含）
	High          int64 // 窗口最高序号（含）
	Priority      int
	Status        string
	RevokeReason  string
	ReadableBytes int64 // 窗口范围内当前可读事件的字节总和
	Events        []EventView
}

// TriggerViews 按触发创建顺序返回所有触发窗口（含已撤销窗口）的视图。
// 每个视图覆盖 [Low, High] 的完整序号区间：可读事件带字节副本，已丢失
// 事件带缺口原因，尚未到达的序号标记为 open。
func (r *Recorder) TriggerViews() []TriggerView {
	views := make([]TriggerView, 0, len(r.triggers))
	for _, t := range r.triggers {
		v := TriggerView{
			ID:           t.ID,
			Anchor:       t.Anchor,
			Before:       t.Before,
			After:        t.After,
			Low:          t.Lo,
			High:         t.Hi,
			Priority:     t.Prio,
			RevokeReason: t.RevokeReason,
			Events:       make([]EventView, 0, t.Hi-t.Lo+1),
		}
		switch {
		case t.Revoked:
			v.Status = StatusRevoked
		case t.Hi >= r.nextSeq:
			v.Status = StatusOpen
		default:
			v.Status = StatusComplete
		}

		for seq := t.Lo; seq <= t.Hi; seq++ {
			ev := EventView{Seq: seq}
			if seq >= r.nextSeq {
				ev.Open = true
			} else if rec, ok := r.records[seq]; ok {
				ev.Size = rec.Size
				if _, inStore := r.store[seq]; inStore {
					ev.Readable = true
					dataCopy := make([]byte, len(rec.Data))
					copy(dataCopy, rec.Data)
					ev.Data = dataCopy
					v.ReadableBytes += rec.Size
				} else {
					ev.GapReason = rec.GapReason
				}
			} else {
				// 不应发生：所有已分配序号都在 records 中。防御性保留。
				ev.GapReason = ReasonEvicted
			}
			v.Events = append(v.Events, ev)
		}
		views = append(views, v)
	}
	return views
}

// snapshot 是可序列化的完整状态，字段全部导出以支持 gob。
type snapshot struct {
	Capacity    int64
	Used        int64
	Records     []*record
	Store       []int64
	Triggers    []*trigger
	NextSeq     int64
	CreatedSeq  int64
	RevokeCount int64
}

// Snapshot 把记录器完整状态封存为不透明字节，可在之后用 Restore 恢复。
// 快照包含全部事件字节、缺口原因与触发（含撤销理由），恢复后的记录器
// 与连续运行的记录器在 TriggerViews 上逐字段一致。
func (r *Recorder) Snapshot() ([]byte, error) {
	s := snapshot{
		Capacity:    r.capacity,
		Used:        r.used,
		Records:     make([]*record, 0, len(r.records)),
		Store:       make([]int64, 0, len(r.store)),
		Triggers:    r.triggers,
		NextSeq:     r.nextSeq,
		CreatedSeq:  r.createdSeq,
		RevokeCount: r.revokeCount,
	}
	// map 顺序不确定，切片按序号排序保证快照字节稳定。
	for seq := int64(1); seq < r.nextSeq; seq++ {
		if rec, ok := r.records[seq]; ok {
			s.Records = append(s.Records, rec)
		}
		if _, ok := r.store[seq]; ok {
			s.Store = append(s.Store, seq)
		}
	}
	var buf bytes.Buffer
	if err := gobEncode(&buf, &s); err != nil {
		return nil, fmt.Errorf("flightrecorder: encode snapshot: %w", err)
	}
	return buf.Bytes(), nil
}

// Restore 从 Snapshot 产生的字节恢复一个记录器。恢复出的记录器可以继续
// 接收事件与触发，其行为与从未中断的连续运行完全一致。
func Restore(data []byte) (*Recorder, error) {
	var s snapshot
	if err := gobDecode(bytes.NewReader(data), &s); err != nil {
		return nil, fmt.Errorf("flightrecorder: decode snapshot: %w", err)
	}
	r := &Recorder{
		capacity:    s.Capacity,
		used:        s.Used,
		records:     make(map[int64]*record, len(s.Records)),
		store:       make(map[int64]struct{}, len(s.Store)),
		triggers:    s.Triggers,
		nextSeq:     s.NextSeq,
		createdSeq:  s.CreatedSeq,
		revokeCount: s.RevokeCount,
	}
	for _, rec := range s.Records {
		r.records[rec.Seq] = rec
	}
	for _, seq := range s.Store {
		r.store[seq] = struct{}{}
	}
	return r, nil
}
