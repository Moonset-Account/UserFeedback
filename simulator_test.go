package ringsim

import (
	"reflect"
	"testing"
)

// ---- 测试辅助 ----

func countKind(t *testing.T, s *Simulator, want string) int {
	t.Helper()
	n := 0
	for _, o := range s.Trace() {
		if o.Kind() == want {
			n++
		}
	}
	return n
}

func firstOfKind(t *testing.T, s *Simulator, want string) Output {
	t.Helper()
	for _, o := range s.Trace() {
		if o.Kind() == want {
			return o
		}
	}
	return nil
}

func hasViolationType(s *Simulator, typ string) bool {
	for _, o := range s.Trace() {
		if v, ok := o.(Violation); ok && v.Type == typ {
			return true
		}
	}
	return false
}

func queueTypes(s *Simulator, from, to NodeID) []string {
	ls := s.link(from, to)
	if ls == nil {
		return nil
	}
	q := ls.dirQueue(from, to)
	if q == nil {
		return nil
	}
	out := make([]string, 0, len(*q))
	for _, p := range *q {
		out = append(out, p.packetType())
	}
	return out
}

// ---- 正常场景：持权发送、排队、令牌转交 ----

func TestLegalSendAndHandover(t *testing.T) {
	// N=5，初始租期 10，续租长度 10。节点 0 持有第 1 代令牌。
	s := NewRing(5, 10, 10)

	// 节点 0 持权，请求立即成为合法发送，并把令牌交给后继 1。
	s.Step(RequestEvent{Node: 0})
	if got := countKind(t, s, "legal-send"); got != 1 {
		t.Fatalf("expected 1 legal-send, got %d", got)
	}
	ls := firstOfKind(t, s, "legal-send").(LegalSend)
	if ls.Node != 0 || ls.Gen != 1 || ls.RequestSeq != 1 {
		t.Fatalf("unexpected legal-send: %+v", ls)
	}
	if ls.Basis == "" {
		t.Fatal("legal-send must carry a hold basis")
	}
	// 发送后必须把令牌交给后继 1。
	h := firstOfKind(t, s, "token-handover").(TokenHandover)
	if h.From != 0 || h.To != 1 || h.Gen != 1 {
		t.Fatalf("unexpected handover: %+v", h)
	}
	if _, hold := s.HeldTokenGeneration(0); hold {
		t.Fatal("node 0 must release the token after sending")
	}
	if s.QueueDepth(0, 1) != 1 {
		t.Fatalf("token should be queued on link 0->1, depth=%d", s.QueueDepth(0, 1))
	}

	// 令牌送到节点 1；节点 1 无请求，持权停留。
	s.Step(DeliverEvent{From: 0, To: 1})
	if _, hold := s.HeldTokenGeneration(1); !hold {
		t.Fatal("node 1 should hold the token while idle")
	}
	// 节点 2 在无令牌时产生两个请求，应排队。
	s.Step(RequestEvent{Node: 2})
	s.Step(RequestEvent{Node: 2})
	if s.PendingRequests(2) != 2 {
		t.Fatalf("node 2 pending = %d, want 2", s.PendingRequests(2))
	}

	// 节点 1 发送后转交；节点 2 持权后两个排队请求都被服务。
	s.Step(RequestEvent{Node: 1})
	s.Step(DeliverEvent{From: 1, To: 2})
	sends := countKind(t, s, "legal-send")
	if sends != 4 {
		t.Fatalf("expected 4 legal sends after queued requests served, got %d", sends)
	}
	if s.PendingRequests(2) != 0 {
		t.Fatalf("node 2 pending after service = %d, want 0", s.PendingRequests(2))
	}
	if hasViolationType(s, "dual-hold") || hasViolationType(s, "spurious-send") {
		t.Fatal("normal operation must not produce violations")
	}
}

func TestPumpDrainsQueuesDeterministically(t *testing.T) {
	s := NewRing(4, 10, 10)
	s.Step(RequestEvent{Node: 0}) // 令牌进入 0->1
	// Pump 投递唯一在途报文；队列清空后令牌停留在节点 1（无请求不转交）。
	s.Step(PumpEvent{Steps: 10})
	if s.QueueDepth(0, 1) != 0 {
		t.Fatalf("queues should be drained, depth=%d", s.QueueDepth(0, 1))
	}
	if g, hold := s.HeldTokenGeneration(1); !hold || g != 1 {
		t.Fatalf("node 1 should hold the gen1 token after draining, gen=%d hold=%v", g, hold)
	}
}

// ---- 分裂：严格多数侧开启新一代，少数侧失败 ----

func TestPartitionMajorityOpensNewGeneration(t *testing.T) {
	// N=5：断 (2,3) 后，{0,1,2} 为 3 节点多数侧，{3,4} 为少数侧。
	s := NewRing(5, 10, 10)
	// 先让令牌离开节点 0，沿环送到节点 4（少数侧），使多数侧无持权者。
	// 空闲节点持权停留，因此每一跳前都要有一个发送请求才会转交。
	s.Step(RequestEvent{Node: 0})
	s.Step(DeliverEvent{From: 0, To: 1})
	for _, id := range []NodeID{1, 2, 3} {
		s.Step(RequestEvent{Node: id})
		s.Step(DeliverEvent{From: id, To: NodeID(int(id) + 1)})
	}
	if _, hold := s.HeldTokenGeneration(4); !hold {
		t.Fatal("setup: token should rest at node 4")
	}
	s.Step(LinkFaultEvent{A: 2, B: 3})
	if s.IsLinkUp(2, 3) {
		t.Fatal("link 2-3 should be down")
	}

	// 租期未到，tick 不应开启新一代。
	s.Step(TickEvent{Clock: 10})
	if got := countKind(t, s, "generation-opened"); got != 0 {
		t.Fatalf("no new generation before lease end, got %d", got)
	}

	// 租期结束：多数侧凭 3/5 严格多数开启第 2 代。
	s.Step(TickEvent{Clock: 11})
	s.Step(PumpEvent{Steps: 100})

	opened := firstOfKind(t, s, "generation-opened")
	if opened == nil {
		t.Fatal("majority side must open a new generation after lease end")
	}
	go2 := opened.(GenerationOpened)
	if go2.Gen != 2 || go2.Coordinator != 0 || go2.MemberCount != 3 || go2.TotalMembers != 5 {
		t.Fatalf("unexpected generation-opened: %+v", go2)
	}
	if len(go2.Voters) != 3 || 2*len(go2.Voters) <= 5 {
		t.Fatalf("voters %v are not a strict majority of 5", go2.Voters)
	}
	if go2.Basis == "" {
		t.Fatal("generation-opened must carry a quorum basis")
	}
	// 少数侧选举必须失败。
	failed := firstOfKind(t, s, "election-failed").(ElectionFailed)
	if failed.Coordinator != 3 || failed.VoterCount != 2 {
		t.Fatalf("unexpected election-failed: %+v", failed)
	}
	if s.CurrentGeneration(0) != 2 || s.CurrentGeneration(3) != 1 {
		t.Fatalf("gens split: node0=%d node3=%d", s.CurrentGeneration(0), s.CurrentGeneration(3))
	}
	// 任何时刻都不应出现双持权。
	if hasViolationType(s, "dual-hold") {
		t.Fatal("partition election must not create dual-hold")
	}
}

func TestMinorityCannotOpenGeneration(t *testing.T) {
	// N=4：断 (1,2)，{2,3} 只有 2/4，不构成严格多数（2*2 不大于 4）。
	s := NewRing(4, 10, 10)
	// 令牌先送到节点 1（多数侧 {0,1}），让两侧都无“等待中的选举干扰”。
	s.Step(RequestEvent{Node: 0})
	s.Step(DeliverEvent{From: 0, To: 1})
	s.Step(LinkFaultEvent{A: 1, B: 2})
	s.Step(TickEvent{Clock: 11})
	s.Step(PumpEvent{Steps: 100})
	if got := countKind(t, s, "generation-opened"); got != 0 {
		t.Fatalf("minority side must not open generation, got %d", got)
	}
	if got := countKind(t, s, "election-failed"); got == 0 {
		t.Fatal("minority election attempt must be recorded as failed")
	}
}

// ---- 合环：旧代缓存令牌与迟到确认回流，被按代次拒绝 ----

func TestStaleTokenAndLateElectionRejected(t *testing.T) {
	s := NewRing(5, 10, 10)
	// 让令牌离开节点 0 并停在节点 4；随后制造分裂并让多数侧升到第 2 代。
	s.Step(RequestEvent{Node: 0})
	s.Step(DeliverEvent{From: 0, To: 1})
	for _, id := range []NodeID{1, 2, 3} {
		s.Step(RequestEvent{Node: id})
		s.Step(DeliverEvent{From: id, To: NodeID(int(id) + 1)})
	}
	s.Step(LinkFaultEvent{A: 2, B: 3})
	s.Step(TickEvent{Clock: 11})
	s.Step(PumpEvent{Steps: 100})
	if s.CurrentGeneration(0) != 2 {
		t.Fatalf("setup: node 0 should be on gen2, got %d", s.CurrentGeneration(0))
	}
	before := countKind(t, s, "stale-packet-rejected")
	// 直接向节点 0 注入一个旧代令牌，模拟合环回流。
	s.Step(RecvEvent{Node: 0, Packet: NewTokenPacket(1, 99, 5, NodeID(4))})
	if got := countKind(t, s, "stale-packet-rejected"); got != before+1 {
		t.Fatal("stale gen-1 token must be rejected after merge")
	}
	rj := firstOfKind(t, s, "stale-packet-rejected").(StalePacketRejected)
	if rj.NodeGen != 2 || rj.PacketGen != 1 {
		t.Fatalf("unexpected rejection: %+v", rj)
	}
	if g, hold := s.HeldTokenGeneration(0); hold && g == 1 {
		t.Fatal("node 0 must not adopt the stale gen1 token")
	}
}

func TestDuplicateTokenSuppressed(t *testing.T) {
	s := NewRing(3, 10, 10)
	s.Step(RequestEvent{Node: 0}) // 令牌（gen1,seq1）进入 0->1
	s.Step(DeliverEvent{From: 0, To: 1})
	// 再次注入同一 TokenID 的迟到副本。
	s.Step(RecvEvent{Node: 1, Packet: NewTokenPacket(1, 1, 10, NodeID(0))})
	rejects := 0
	for _, o := range s.Trace() {
		if v, ok := o.(StalePacketRejected); ok && v.Reason != "" {
			rejects++
		}
	}
	if rejects == 0 {
		t.Fatal("duplicate token copy must be suppressed via token-id cache")
	}
}

func TestMergeDeliversQueuedStaleTokenAndRejects(t *testing.T) {
	// N=3：断 (1,2) 后多数侧 {0,1} 升 gen2；合环时让节点 2 先采纳 gen2，
	// 随后一枚合环前缓存的 gen1 旧代令牌回流，必须按代次拒绝。
	s := NewRing(3, 10, 10)
	s.Step(LinkFaultEvent{A: 1, B: 2})
	s.Step(TickEvent{Clock: 11})
	s.Step(PumpEvent{Steps: 100}) // {0,1} 两票 = 2*2>3，开启 gen2
	if s.CurrentGeneration(1) != 2 {
		t.Fatalf("setup: node 1 should be gen2, got %d", s.CurrentGeneration(1))
	}
	// 合环：gen2 新令牌沿环送达节点 2，节点 2 采纳新一代。
	s.Step(LinkRepairEvent{A: 1, B: 2})
	s.Step(PumpEvent{Steps: 100})
	if s.CurrentGeneration(2) != 2 {
		t.Fatalf("node 2 should adopt gen2 after merge, got %d", s.CurrentGeneration(2))
	}
	// 合环前缓存的 gen1 令牌此刻回流（例如来自节点 2 相邻链路的持久队列）。
	before := countKind(t, s, "stale-packet-rejected")
	s.Step(RecvEvent{Node: 2, Packet: NewTokenPacket(1, 1, 10, NodeID(1))})
	if got := countKind(t, s, "stale-packet-rejected"); got != before+1 {
		t.Fatal("cached stale token returning after merge must be rejected")
	}
	rj := firstOfKind(t, s, "stale-packet-rejected").(StalePacketRejected)
	if rj.PacketGen != 1 || rj.NodeGen != 2 {
		t.Fatalf("rejection must reference gen1 packet vs node gen2: %+v", rj)
	}
}

// ---- 租期边界与节点故障 ----

func TestLeaseBoundary(t *testing.T) {
	s := NewRing(5, 10, 10)
	// 令牌先流转到节点 4，避免多数侧持权而跳过选举。
	s.Step(RequestEvent{Node: 0})
	s.Step(DeliverEvent{From: 0, To: 1})
	for _, id := range []NodeID{1, 2, 3} {
		s.Step(RequestEvent{Node: id})
		s.Step(DeliverEvent{From: id, To: NodeID(int(id) + 1)})
	}
	s.Step(LinkFaultEvent{A: 2, B: 3})
	// clock == leaseEnd（10）仍不允许选举；clock=11 才允许。
	s.Step(TickEvent{Clock: 10})
	if got := countKind(t, s, "election-failed") + countKind(t, s, "generation-opened"); got != 0 {
		t.Fatal("no election may complete at or before lease end")
	}
	s.Step(TickEvent{Clock: 11})
	s.Step(PumpEvent{Steps: 100})
	if got := countKind(t, s, "generation-opened"); got != 1 {
		t.Fatalf("exactly one new generation after lease expiry, got %d", got)
	}
}

func TestNodeFaultLosesTokenAndRestartRejoins(t *testing.T) {
	s := NewRing(4, 10, 10)
	s.Step(RequestEvent{Node: 0}) // 令牌进入 0->1 在途队列
	if s.QueueDepth(0, 1) != 1 {
		t.Fatal("setup: token should be in flight on 0->1")
	}
	s.Step(NodeFaultEvent{Node: 1})
	if s.IsAlive(1) {
		t.Fatal("node 1 should be down")
	}
	// 相邻链路上的在途报文随节点宕机丢失。
	if s.QueueDepth(0, 1) != 0 {
		t.Fatalf("in-flight packets adjacent to crashed node must be dropped, depth=%d", s.QueueDepth(0, 1))
	}
	// 宕机节点收包直接丢弃，也不会成为持权者。
	s.Step(RecvEvent{Node: 1, Packet: NewTokenPacket(1, 1, 10, 0)})
	if hasViolationType(s, "dual-hold") {
		t.Fatal("dead node cannot be a token holder")
	}
	s.Step(NodeRestartEvent{Node: 1})
	if !s.IsAlive(1) {
		t.Fatal("node 1 should be alive after restart")
	}
	if _, hold := s.HeldTokenGeneration(1); hold {
		t.Fatal("restarted node must not resurrect a token")
	}
	if s.CurrentGeneration(1) != 1 {
		t.Fatal("restarted node retains its durable generation view")
	}
}

// ---- 快照续跑 ----

func TestSnapshotResume(t *testing.T) {
	s := NewRing(5, 10, 10)
	s.Step(RequestEvent{Node: 0})
	s.Step(LinkFaultEvent{A: 2, B: 3})
	s.Step(TickEvent{Clock: 11})
	s.Step(PumpEvent{Steps: 100})
	snap := s.SaveSnapshot()

	data, err := snap.Encode()
	if err != nil {
		t.Fatalf("snapshot encode: %v", err)
	}
	decoded, err := DecodeSnapshot(data)
	if err != nil {
		t.Fatalf("snapshot decode: %v", err)
	}
	resumed := decoded.Restore()

	// 续跑后继续施加相同事件，两条轨迹必须完全一致。
	follow := []Event{
		RequestEvent{Node: 0},
		TickEvent{Clock: 25},
		PumpEvent{Steps: 50},
		LinkRepairEvent{A: 2, B: 3},
		PumpEvent{Steps: 50},
	}
	for _, e := range follow {
		s.Step(e)
		resumed.Step(e)
	}
	if !reflect.DeepEqual(s.Trace(), resumed.Trace()) {
		t.Fatal("traces diverge after snapshot resume")
	}
	if resumed.Clock() != s.Clock() || resumed.EventCount != s.EventCount {
		t.Fatalf("resumed state mismatch: clock %d/%d events %d/%d",
			resumed.Clock(), s.Clock(), resumed.EventCount, s.EventCount)
	}
}

// ---- 违例检测 ----

func TestDualHoldDetected(t *testing.T) {
	s := NewRing(4, 10, 10)
	// 正常路径只有一枚令牌；注入第二枚同代令牌给节点 2，制造双持权。
	s.Step(RecvEvent{Node: 2, Packet: NewTokenPacket(1, 7, 10, NodeID(3))})
	if !hasViolationType(s, "dual-hold") {
		t.Fatal("simulator must detect dual-hold when two nodes hold same-generation tokens")
	}
	v := firstOfKind(t, s, "violation:dual-hold").(Violation)
	if v.EventIndex <= 0 || len(v.Nodes) < 2 {
		t.Fatalf("dual-hold violation must carry event index and holders: %+v", v)
	}
}

func TestSpuriousSendDetected(t *testing.T) {
	s := NewRing(3, 10, 10)
	// 节点 0 持权但没有任何排队请求；测试钩子模拟“无请求却发送”。
	if s.PendingRequests(0) != 0 {
		t.Fatal("setup: node 0 request queue must be empty")
	}
	s.DebugForceSendAttempt(0)
	if !hasViolationType(s, "spurious-send") {
		t.Fatal("simulator must detect a send with no pending request")
	}
}

// ---- 交错枚举 ----

func TestEnumerateIndependentEvents(t *testing.T) {
	base := NewRing(5, 10, 10).SaveSnapshot()
	events := []CausalEvent{
		{ID: 1, Event: RequestEvent{Node: 1}}, // 无令牌：仅排队
		{ID: 2, Event: RequestEvent{Node: 2}},
		{ID: 3, Event: RequestEvent{Node: 3}},
	}
	rep, err := EnumerateInterleavings(base, events, 0)
	if err != nil {
		t.Fatalf("enumerate: %v", err)
	}
	// 三个无因果关系事件的全序为 3! = 6。
	if rep.TotalInterleavings != 6 {
		t.Fatalf("expected 6 interleavings, got %d", rep.TotalInterleavings)
	}
	if rep.Violating != 0 || rep.ShortestViolatingPrefix != nil {
		t.Fatal("benign request interleavings must not violate safety")
	}
}

func TestEnumerateRespectsCausalOrder(t *testing.T) {
	base := NewRing(5, 10, 10).SaveSnapshot()
	events := []CausalEvent{
		{ID: 1, Event: TickEvent{Clock: 5}},
		{ID: 2, Event: TickEvent{Clock: 6}, After: []int{1}},
		{ID: 3, Event: TickEvent{Clock: 7}, After: []int{2}},
	}
	rep, err := EnumerateInterleavings(base, events, 0)
	if err != nil {
		t.Fatalf("enumerate: %v", err)
	}
	// 全序约束下只剩一种线性化。
	if rep.TotalInterleavings != 1 {
		t.Fatalf("chain causality allows 1 interleaving, got %d", rep.TotalInterleavings)
	}
}

func TestEnumerateFindsShortestDualHoldPrefix(t *testing.T) {
	base := NewRing(4, 10, 10).SaveSnapshot()
	events := []CausalEvent{
		// 第一枚额外令牌：节点 2 持权，此时与节点 0 构成双持权。
		{ID: 1, Event: RecvEvent{Node: 2, Packet: NewTokenPacket(1, 7, 10, 3)}},
		// 后续良性事件不应掩盖已定位的最短前缀。
		{ID: 2, Event: RequestEvent{Node: 1}},
		{ID: 3, Event: RequestEvent{Node: 3}},
	}
	rep, err := EnumerateInterleavings(base, events, 0)
	if err != nil {
		t.Fatalf("enumerate: %v", err)
	}
	if rep.Violating == 0 {
		t.Fatal("interleavings containing the injected token must violate dual-hold")
	}
	if rep.ShortestViolationType != "dual-hold" || rep.PrefixEventCount != 1 {
		t.Fatalf("shortest prefix should be the single injection event, got type=%q len=%d",
			rep.ShortestViolationType, rep.PrefixEventCount)
	}
	if !reflect.DeepEqual(rep.ShortestViolatingPrefix, []int{1}) {
		t.Fatalf("unexpected shortest prefix: %v", rep.ShortestViolatingPrefix)
	}
}

func TestEnumerateRejectsTooManyEvents(t *testing.T) {
	base := NewRing(3, 10, 10).SaveSnapshot()
	var events []CausalEvent
	for i := 0; i <= MaxEnumerateEvents; i++ {
		events = append(events, CausalEvent{ID: i, Event: RequestEvent{Node: 0}})
	}
	if _, err := EnumerateInterleavings(base, events, 0); err == nil {
		t.Fatal("enumeration beyond the cap must return an error instead of exploding")
	}
}
