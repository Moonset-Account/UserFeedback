package flightrecorder_test

import (
	"bytes"
	"testing"

	fr "flightrecorder"
)

// payload 生成可预测的事件字节：第 seq 条事件为 seq 个字节，字节值循环
// 取 seq，方便断言数据完整性与共享存储。
func payload(seq int64) []byte {
	b := make([]byte, seq)
	for i := range b {
		b[i] = byte(seq)
	}
	return b
}

func ingestN(t *testing.T, r *fr.Recorder, n int) []int64 {
	t.Helper()
	seqs := make([]int64, 0, n)
	for i := 1; i <= n; i++ {
		seqs = append(seqs, r.Ingest(payload(int64(i))))
	}
	return seqs
}

func findView(t *testing.T, views []fr.TriggerView, id string) fr.TriggerView {
	t.Helper()
	for _, v := range views {
		if v.ID == id {
			return v
		}
	}
	t.Fatalf("trigger %q not found", id)
	return fr.TriggerView{}
}

func eventAt(v fr.TriggerView, seq int64) fr.EventView {
	idx := seq - v.Low
	return v.Events[idx]
}

// 基本窗口：前后保留、可读字节、尾部 open、数据副本与输入隔离。
func TestBasicWindow(t *testing.T) {
	r := fr.New(1000)
	seqs := ingestN(t, r, 10) // 事件 i 占 i 字节，共 55 字节
	if got := r.Head(); got != 11 {
		t.Fatalf("Head = %d, want 11", got)
	}
	if err := r.AddTrigger("t1", seqs[4], 2, 3, 0); err != nil { // anchor=5, 窗口 3..8
		t.Fatalf("AddTrigger: %v", err)
	}

	views := r.TriggerViews()
	if len(views) != 1 {
		t.Fatalf("got %d views, want 1", len(views))
	}
	v := views[0]
	if v.ID != "t1" || v.Low != 3 || v.High != 8 || v.Status != fr.StatusComplete {
		t.Fatalf("unexpected view: %+v", v)
	}
	// 3+4+5+6+7+8 = 33
	if v.ReadableBytes != 33 {
		t.Fatalf("ReadableBytes = %d, want 33", v.ReadableBytes)
	}
	for _, ev := range v.Events {
		if !ev.Readable || ev.Open || ev.GapReason != "" {
			t.Fatalf("seq %d expected readable closed event, got %+v", ev.Seq, ev)
		}
		if !bytes.Equal(ev.Data, payload(ev.Seq)) {
			t.Fatalf("seq %d data mismatch", ev.Seq)
		}
	}

	// 尾部 open：after 延伸到尚未到达的序号。
	if err := r.AddTrigger("tail", seqs[9], 1, 5, 0); err != nil { // 窗口 9..15
		t.Fatalf("AddTrigger: %v", err)
	}
	v = findView(t, r.TriggerViews(), "tail")
	if v.Status != fr.StatusOpen || v.Low != 9 || v.High != 15 {
		t.Fatalf("tail view = %+v", v)
	}
	ev9 := eventAt(v, 9)
	if !ev9.Readable {
		t.Fatalf("seq 9 should be readable: %+v", ev9)
	}
	for seq := int64(11); seq <= 15; seq++ {
		ev := eventAt(v, seq)
		if !ev.Open || ev.Readable || ev.GapReason != "" {
			t.Fatalf("seq %d expected open, got %+v", seq, ev)
		}
	}
	// 9+10 = 19；11..15 尚未到达，不计入可读字节。
	if v.ReadableBytes != 19 {
		t.Fatalf("tail ReadableBytes = %d, want 19", v.ReadableBytes)
	}

	// 数据副本隔离：修改返回的 Data 不影响记录器内部状态。
	views = r.TriggerViews()
	v = findView(t, views, "t1")
	ev := eventAt(v, 5)
	ev.Data[0] = 0xFF
	again := eventAt(findView(t, r.TriggerViews(), "t1"), 5)
	if again.Data[0] != byte(5) {
		t.Fatalf("internal data aliased by returned slice")
	}

	// 输入切片隔离：Ingest 复制入参。
	buf := []byte{1, 2, 3}
	seq := r.Ingest(buf)
	buf[0] = 99
	got := eventAt(findView(t, r.TriggerViews(), "tail"), seq)
	if seq != 11 || !got.Readable || got.Data[0] != 1 {
		t.Fatalf("input not copied, got %+v", got)
	}
}

// 重叠触发：同一条底层事件只占一份空间，且任一存活窗口覆盖即受保护。
func TestOverlappingWindows(t *testing.T) {
	r := fr.New(100)
	ingestN(t, r, 10) // 55 字节
	before := r.UsedBytes()

	if err := r.AddTrigger("a", 5, 4, 4, 0); err != nil { // 1..9
		t.Fatalf("AddTrigger: %v", err)
	}
	if err := r.AddTrigger("b", 7, 2, 2, 1); err != nil { // 5..9，与 a 重叠
		t.Fatalf("AddTrigger: %v", err)
	}
	if r.UsedBytes() != before {
		t.Fatalf("triggers must not copy events: used %d -> %d", before, r.UsedBytes())
	}

	// 再写入事件 11..15（共 65 字节，容量 100）。
	// 不受保护的最旧事件 10 先被逐出；1..9 被窗口 a 保护。
	for i := 11; i <= 15; i++ {
		r.Ingest(payload(int64(i)))
	}
	if r.UsedBytes() > r.Capacity() {
		t.Fatalf("used %d exceeds capacity %d", r.UsedBytes(), r.Capacity())
	}

	views := r.TriggerViews()
	va := findView(t, views, "a")
	vb := findView(t, views, "b")
	if va.Status != fr.StatusComplete || vb.Status != fr.StatusComplete {
		t.Fatalf("statuses = %q, %q", va.Status, vb.Status)
	}
	// 两窗口的交集事件读取同一份数据。
	for seq := int64(5); seq <= 9; seq++ {
		ea := eventAt(va, seq)
		eb := eventAt(vb, seq)
		if !ea.Readable || !eb.Readable || !bytes.Equal(ea.Data, eb.Data) {
			t.Fatalf("seq %d shared event mismatch: %+v %+v", seq, ea, eb)
		}
	}
	// 窗口 a 内全部可读（1..9 受保护），可读字节 1+...+9 = 45。
	if va.ReadableBytes != 45 {
		t.Fatalf("a ReadableBytes = %d, want 45", va.ReadableBytes)
	}
	// 事件 10 不在任何窗口内，已被逐出。
	if readable, ok := lookupRecord(r, 10); ok && readable {
		t.Fatalf("seq 10 should have been evicted")
	}
}

// 辅助：通过视图侧面判断某序号当前是否还在缓冲中。
func lookupRecord(r *fr.Recorder, seq int64) (bool, bool) {
	for _, v := range r.TriggerViews() {
		if seq >= v.Low && seq <= v.High {
			ev := eventAt(v, seq)
			return ev.Readable, true
		}
	}
	return false, false
}

// 环形覆盖产生缺口；晚到的触发如实列出缺口原因；open 与缺口并存。
func TestEvictionAndGap(t *testing.T) {
	r := fr.New(30)
	ingestN(t, r, 7) // 28 字节，全部装得下
	// 事件 8（8 字节）写入：循环终止条件是 used+8 <= 30，即 used <= 22。
	// 逐出 1..3（共 6 字节）后 used=22，22+8=30 <= 30，停止。
	r.Ingest(payload(8))
	if r.UsedBytes() != 30 {
		t.Fatalf("used = %d, want 30", r.UsedBytes())
	}

	// 晚到的触发覆盖 1..10：1..3 是 evicted 缺口，4..8 可读，9..10 open。
	if err := r.AddTrigger("late", 6, 5, 4, 0); err != nil { // 1..10
		t.Fatalf("AddTrigger: %v", err)
	}
	v := findView(t, r.TriggerViews(), "late")
	if v.Status != fr.StatusOpen {
		t.Fatalf("status = %q, want open", v.Status)
	}
	for seq := int64(1); seq <= 3; seq++ {
		ev := eventAt(v, seq)
		if ev.Readable || ev.Open || ev.GapReason != fr.ReasonEvicted {
			t.Fatalf("seq %d expected evicted gap, got %+v", seq, ev)
		}
		if ev.Size != seq {
			t.Fatalf("seq %d gap should retain declared size %d, got %d", seq, seq, ev.Size)
		}
	}
	for seq := int64(4); seq <= 8; seq++ {
		if ev := eventAt(v, seq); !ev.Readable {
			t.Fatalf("seq %d expected readable, got %+v", seq, ev)
		}
	}
	for seq := int64(9); seq <= 10; seq++ {
		if ev := eventAt(v, seq); !ev.Open {
			t.Fatalf("seq %d expected open, got %+v", seq, ev)
		}
	}
	// 4+5+6+7+8 = 30
	if v.ReadableBytes != 30 {
		t.Fatalf("ReadableBytes = %d, want 30", v.ReadableBytes)
	}

	// 受保护事件不可被逐出：再写事件 9（9 字节），缓冲内全部受窗口保护，
	// 没有可逐出的无保护事件 -> 该窗口自身被整窗撤销后才能继续。
	r.Ingest(payload(9))
	v = findView(t, r.TriggerViews(), "late")
	if v.Status != fr.StatusRevoked || v.RevokeReason == "" {
		t.Fatalf("expected revoked with reason, got %+v", v)
	}
	// 撤销后窗口不再保护事件，最旧事件开始被逐出；窗口视图内被逐出的
	// 序号表现为 evicted 缺口，撤销理由保留在视图上。
	ev5 := eventAt(v, 5)
	if ev5.Readable {
		t.Fatalf("seq 5 should become a gap after window revocation, got %+v", ev5)
	}
}

// 容量压力下按优先级整窗撤销：低优先级（数值小）先撤销，撤销后重算保护。
func TestRevokePriority(t *testing.T) {
	r := fr.New(40)
	ingestN(t, r, 5) // 15 字节
	// lo 优先级 0（低）：窗口 1..3；hi 优先级 10（高）：窗口 3..5。
	if err := r.AddTrigger("lo", 2, 1, 1, 0); err != nil {
		t.Fatalf("AddTrigger: %v", err)
	}
	if err := r.AddTrigger("hi", 4, 1, 1, 10); err != nil {
		t.Fatalf("AddTrigger: %v", err)
	}
	// 当前缓冲 15 字节；两窗口保护 1..5，无保护空间理论为 25 字节，但
	// 写入一条 26 字节事件（仍不超过总容量 40）时，没有任何无保护事件可
	// 逐（缓冲内全部受保护），只能整窗撤销：低优先级 lo 先被撤销。
	r.Ingest(make([]byte, 26))

	views := r.TriggerViews()
	lo := findView(t, views, "lo")
	hi := findView(t, views, "hi")
	if lo.Status != fr.StatusRevoked {
		t.Fatalf("low-priority window should be revoked first, got %+v", lo)
	}
	if hi.Status == fr.StatusRevoked {
		t.Fatalf("high-priority window must survive, got %+v", hi)
	}
	if lo.RevokeReason == "" {
		t.Fatalf("revoked window must carry a reason")
	}
	// 高优先级窗口保护的 3..5 仍然可读。
	for seq := int64(3); seq <= 5; seq++ {
		if ev := eventAt(hi, seq); !ev.Readable {
			t.Fatalf("protected seq %d should stay readable, got %+v", seq, ev)
		}
	}
	if r.UsedBytes() > r.Capacity() {
		t.Fatalf("used %d over capacity %d", r.UsedBytes(), r.Capacity())
	}
}

// 同级触发按创建先后撤销。
func TestRevokeSamePriorityFIFO(t *testing.T) {
	r := fr.New(20)
	ingestN(t, r, 4)                                          // 10 字节
	if err := r.AddTrigger("first", 2, 1, 1, 5); err != nil { // 1..3
		t.Fatalf("AddTrigger: %v", err)
	}
	if err := r.AddTrigger("second", 3, 1, 1, 5); err != nil { // 2..4
		t.Fatalf("AddTrigger: %v", err)
	}
	// 缓冲 10 字节且 1..4 全部受保护；写入 11 字节事件（不超过容量 20）
	// 时没有无保护事件可逐，触发整窗撤销，同级中先创建的 first 被撤销。
	r.Ingest(make([]byte, 11))
	views := r.TriggerViews()
	first := findView(t, views, "first")
	second := findView(t, views, "second")
	if first.Status != fr.StatusRevoked {
		t.Fatalf("earlier same-priority window should be revoked first, got %+v", first)
	}
	if second.Status == fr.StatusRevoked {
		t.Fatalf("later same-priority window should survive, got %+v", second)
	}
}

// 单条超限：留下 oversize 缺口原因，不占空间，不影响后续编号与其他事件。
func TestOversizeEvent(t *testing.T) {
	r := fr.New(10)
	seq1 := r.Ingest([]byte{1, 2, 3})    // 3 字节
	bigSeq := r.Ingest(make([]byte, 11)) // 超限，编号仍分配
	seq3 := r.Ingest([]byte{4, 5})       // 2 字节
	if bigSeq != seq1+1 || seq3 != bigSeq+1 {
		t.Fatalf("sequence not monotonic: %d %d %d", seq1, bigSeq, seq3)
	}
	if r.UsedBytes() != 5 {
		t.Fatalf("oversize event must not occupy space, used = %d", r.UsedBytes())
	}
	if err := r.AddTrigger("t", seq3, 2, 1, 0); err != nil { // 窗口 1..4
		t.Fatalf("AddTrigger: %v", err)
	}
	v := findView(t, r.TriggerViews(), "t")
	big := eventAt(v, bigSeq)
	if big.Readable || big.Open || big.GapReason != fr.ReasonOversize {
		t.Fatalf("oversize seq should be a gap with oversize reason, got %+v", big)
	}
	if big.Size != 11 {
		t.Fatalf("oversize gap should retain declared size 11, got %d", big.Size)
	}
	if ev := eventAt(v, seq1); !ev.Readable || len(ev.Data) != 3 {
		t.Fatalf("normal event before oversize should stay readable: %+v", ev)
	}
	if ev := eventAt(v, seq3); !ev.Readable {
		t.Fatalf("normal event after oversize should stay readable: %+v", ev)
	}
}

// op 是驱动两台记录器执行相同交错操作的一步。
type op struct {
	kind   string // "ingest" | "trigger"
	data   []byte // ingest
	id     string // trigger
	anchor int64
	before int64
	after  int64
	prio   int
}

func applyOp(t *testing.T, r *fr.Recorder, o op) {
	t.Helper()
	switch o.kind {
	case "ingest":
		r.Ingest(o.data)
	case "trigger":
		if err := r.AddTrigger(o.id, o.anchor, o.before, o.after, o.prio); err != nil {
			t.Fatalf("AddTrigger(%s): %v", o.id, err)
		}
	default:
		t.Fatalf("unknown op %q", o.kind)
	}
}

func assertViewsEqual(t *testing.T, got, want []fr.TriggerView) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("view count = %d, want %d", len(got), len(want))
	}
	for i := range got {
		g, w := got[i], want[i]
		if g.ID != w.ID || g.Anchor != w.Anchor || g.Before != w.Before || g.After != w.After ||
			g.Low != w.Low || g.High != w.High || g.Priority != w.Priority ||
			g.Status != w.Status || g.RevokeReason != w.RevokeReason ||
			g.ReadableBytes != w.ReadableBytes {
			t.Fatalf("view %d header mismatch:\n got %+v\nwant %+v", i, g, w)
		}
		if len(g.Events) != len(w.Events) {
			t.Fatalf("view %s event count = %d, want %d", g.ID, len(g.Events), len(w.Events))
		}
		for j := range g.Events {
			ge, we := g.Events[j], w.Events[j]
			if ge.Seq != we.Seq || ge.Size != we.Size || ge.Readable != we.Readable ||
				ge.Open != we.Open || ge.GapReason != we.GapReason || !bytes.Equal(ge.Data, we.Data) {
				t.Fatalf("view %s event %d mismatch:\n got %+v\nwant %+v", g.ID, ge.Seq, ge, we)
			}
		}
	}
}

// 封存/恢复：恢复后继续输入，每一步的触发范围、可读字节、撤销理由与
// 连续运行逐字段一致；再次封存的字节也一致。
func TestSnapshotParity(t *testing.T) {
	ops := []op{
		{kind: "ingest", data: payload(1)},
		{kind: "ingest", data: payload(2)},
		{kind: "ingest", data: payload(3)},
		{kind: "trigger", id: "t1", anchor: 2, before: 1, after: 2, prio: 0},
		{kind: "ingest", data: payload(4)},
		{kind: "ingest", data: make([]byte, 50)}, // 超限事件
		{kind: "ingest", data: payload(5)},
		{kind: "trigger", id: "t2", anchor: 4, before: 3, after: 3, prio: 10},
		{kind: "ingest", data: payload(6)},
		{kind: "ingest", data: payload(7)},
		{kind: "ingest", data: payload(8)}, // 触发撤销/逐出
		{kind: "ingest", data: payload(9)},
		{kind: "trigger", id: "t3", anchor: 7, before: 6, after: 2, prio: 5},
		{kind: "ingest", data: payload(10)},
	}

	// 连续运行的参照记录器。
	continuous := fr.New(30)
	// 将在中途封存的记录器。
	sealed := fr.New(30)

	const sealAfter = 6 // 执行前 6 步后封存
	for i, o := range ops {
		applyOp(t, continuous, o)
		applyOp(t, sealed, o)
		if i == sealAfter-1 {
			snap, err := sealed.Snapshot()
			if err != nil {
				t.Fatalf("Snapshot: %v", err)
			}
			restored, err := fr.Restore(snap)
			if err != nil {
				t.Fatalf("Restore: %v", err)
			}
			// 封存时刻立即一致。
			assertViewsEqual(t, restored.TriggerViews(), continuous.TriggerViews())
			if restored.Head() != continuous.Head() ||
				restored.UsedBytes() != continuous.UsedBytes() ||
				restored.Capacity() != continuous.Capacity() {
				t.Fatalf("restored scalar state mismatch")
			}
			// 用恢复出的记录器替换 sealed，继续后续操作。
			sealed = restored
		}
		if i >= sealAfter-1 {
			assertViewsEqual(t, sealed.TriggerViews(), continuous.TriggerViews())
		}
	}

	// 最终状态再次封存：两条路径的快照字节一致。
	snapCont, err := continuous.Snapshot()
	if err != nil {
		t.Fatalf("Snapshot continuous: %v", err)
	}
	snapSealed, err := sealed.Snapshot()
	if err != nil {
		t.Fatalf("Snapshot sealed: %v", err)
	}
	if !bytes.Equal(snapCont, snapSealed) {
		t.Fatalf("snapshot bytes diverge after identical operation streams")
	}

	// 从最终快照恢复，视图仍与连续运行一致。
	replay, err := fr.Restore(snapCont)
	if err != nil {
		t.Fatalf("Restore final: %v", err)
	}
	assertViewsEqual(t, replay.TriggerViews(), continuous.TriggerViews())
}

// 交错场景：触发、超限、撤销、晚到窗口与 open 尾部在同一流中交替出现。
func TestInterleaved(t *testing.T) {
	r := fr.New(25)
	r.Ingest(payload(1))
	r.Ingest(payload(2))
	if err := r.AddTrigger("early", 1, 0, 2, 2); err != nil { // 1..3, prio 高(2)
		t.Fatalf("AddTrigger: %v", err)
	}
	r.Ingest(make([]byte, 26))                              // seq3 超限缺口
	r.Ingest(payload(3))                                    // seq4
	if err := r.AddTrigger("mid", 4, 3, 3, 0); err != nil { // 1..7, prio 低
		t.Fatalf("AddTrigger: %v", err)
	}
	r.Ingest(payload(4)) // seq5
	r.Ingest(payload(5)) // seq6
	r.Ingest(payload(6)) // seq7
	// 此刻缓冲内事件全部落在某存活窗口内。再写 20 字节（不超过容量 25）：
	// 没有无保护事件可逐，低优先级 mid 被整窗撤销，高优先级 early 存活。
	r.Ingest(make([]byte, 20)) // seq8

	views := r.TriggerViews()
	early := findView(t, views, "early")
	mid := findView(t, views, "mid")

	// 低优先级 mid 先被撤销；early 存活。
	if mid.Status != fr.StatusRevoked || mid.RevokeReason == "" {
		t.Fatalf("mid should be revoked: %+v", mid)
	}
	if early.Status == fr.StatusRevoked {
		t.Fatalf("early should survive: %+v", early)
	}
	// early 窗口 1..3：seq3 恒为 oversize 缺口。
	ev3 := eventAt(early, 3)
	if ev3.GapReason != fr.ReasonOversize || ev3.Readable || ev3.Open {
		t.Fatalf("seq3 must be oversize gap: %+v", ev3)
	}
	// mid 即便被撤销，视图仍覆盖完整 1..7 区间且带撤销理由。
	if mid.Low != 1 || mid.High != 7 || len(mid.Events) != 7 {
		t.Fatalf("revoked view range altered: %+v", mid)
	}
	if r.UsedBytes() > r.Capacity() {
		t.Fatalf("capacity invariant broken: %d > %d", r.UsedBytes(), r.Capacity())
	}
}

// 边界：零字节事件、零容量记录器、非法输入。
func TestEdgeCases(t *testing.T) {
	r := fr.New(10)
	s1 := r.Ingest(nil)
	s2 := r.Ingest([]byte{})
	if s2 != s1+1 || r.UsedBytes() != 0 {
		t.Fatalf("zero-size events: seqs %d,%d used %d", s1, s2, r.UsedBytes())
	}
	if err := r.AddTrigger("z", s2, 1, 0, 0); err != nil {
		t.Fatalf("AddTrigger: %v", err)
	}
	v := findView(t, r.TriggerViews(), "z")
	for _, ev := range v.Events {
		if !ev.Readable || ev.Open || ev.Size != 0 || ev.Data == nil {
			t.Fatalf("zero-size event should be readable with non-nil empty data: %+v", ev)
		}
	}

	// 零容量：任何非空事件都是 oversize 缺口；零字节事件可读。
	z := fr.New(0)
	z1 := z.Ingest([]byte{1})
	z2 := z.Ingest(nil)
	if z.UsedBytes() != 0 {
		t.Fatalf("zero-capacity used = %d", z.UsedBytes())
	}
	if err := z.AddTrigger("z", z2, 1, 1, 0); err != nil {
		t.Fatalf("AddTrigger: %v", err)
	}
	zv := findView(t, z.TriggerViews(), "z")
	if ev := eventAt(zv, z1); ev.GapReason != fr.ReasonOversize || ev.Readable {
		t.Fatalf("zero-capacity non-empty event should be oversize: %+v", ev)
	}
	if ev := eventAt(zv, z2); !ev.Readable {
		t.Fatalf("zero-size event should be readable even at zero capacity: %+v", ev)
	}
	if ev := eventAt(zv, z2+1); !ev.Open {
		t.Fatalf("tail should be open: %+v", ev)
	}

	// 非法输入。
	if err := r.AddTrigger("", 1, 0, 0, 0); err == nil {
		t.Fatal("empty id should fail")
	}
	if err := r.AddTrigger("z", 1, 0, 0, 0); err == nil {
		t.Fatal("duplicate id should fail")
	}
	if err := r.AddTrigger("bad", r.Head(), 0, 0, 0); err == nil {
		t.Fatal("anchor at Head (not yet arrived) should fail")
	}
	if err := r.AddTrigger("bad2", 0, 0, 0, 0); err == nil {
		t.Fatal("anchor 0 should fail")
	}
	if err := r.AddTrigger("bad3", 1, -1, 0, 0); err == nil {
		t.Fatal("negative before should fail")
	}
	if err := r.AddTrigger("bad4", 1, 0, -1, 0); err == nil {
		t.Fatal("negative after should fail")
	}
}

func TestNewNegativeCapacityPanics(t *testing.T) {
	defer func() {
		if recover() == nil {
			t.Fatal("New with negative capacity should panic")
		}
	}()
	fr.New(-1)
}

// 损坏快照应返回错误而不是 panic。
func TestRestoreCorrupt(t *testing.T) {
	if _, err := fr.Restore([]byte("not-a-gob-snapshot")); err == nil {
		t.Fatal("corrupt snapshot should return error")
	}
	if _, err := fr.Restore(nil); err == nil {
		t.Fatal("nil snapshot should return error")
	}
}
