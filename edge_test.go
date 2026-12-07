package ringsim

import (
	"testing"
)

// 无效/越界事件必须被安全忽略，而不是 panic。
func TestInvalidEventsAreIgnored(t *testing.T) {
	s := NewRing(4, 10, 10)
	before := len(s.Trace())
	s.Step(RequestEvent{Node: 99})
	s.Step(LinkFaultEvent{A: 0, B: 2})   // 非相邻链路
	s.Step(LinkRepairEvent{A: 0, B: 99}) // 越界节点
	s.Step(NodeFaultEvent{Node: 99})
	s.Step(NodeRestartEvent{Node: 99})
	s.Step(DeliverEvent{From: 0, To: 2}) // 非相邻
	s.Step(TickEvent{Clock: -5})         // 时钟倒退
	if len(s.Trace()) != before {
		t.Fatal("invalid events must not produce outputs")
	}
	if s.Clock() != 0 {
		t.Fatalf("clock must not move backwards, got %d", s.Clock())
	}
	// 对宕机节点的请求与收包被忽略。
	s.Step(NodeFaultEvent{Node: 1})
	s.Step(RequestEvent{Node: 1})
	if s.PendingRequests(1) != 0 {
		t.Fatal("requests to a dead node must be dropped")
	}
}

// 重复宕机/重启是幂等的。
func TestFaultRestartIdempotent(t *testing.T) {
	s := NewRing(3, 10, 10)
	s.Step(NodeFaultEvent{Node: 1})
	s.Step(NodeFaultEvent{Node: 1}) // 已宕机，无副作用
	if s.IsAlive(1) {
		t.Fatal("node 1 should stay down")
	}
	s.Step(NodeRestartEvent{Node: 1})
	s.Step(NodeRestartEvent{Node: 1}) // 已存活，无副作用
	if !s.IsAlive(1) {
		t.Fatal("node 1 should stay alive")
	}
}

// 迟到（旧代）与跳跃代次的选举确认都被拒绝。
func TestElectionPacketValidation(t *testing.T) {
	s := NewRing(4, 10, 10)
	// 旧代选举：gen <= 当前代。
	old := &electionPacket{
		ElectionID:  ElectionID{Gen: 1, Seq: 1},
		Gen:         1,
		Coordinator: 0,
		Members:     []NodeID{0, 1, 2, 3},
		Voters:      []NodeID{0},
		From:        0,
		LeaseEnd:    20,
	}
	s.Step(RecvEvent{Node: 1, Packet: old})
	// 跳跃代次选举：gen 比当前代大超过 1。
	jump := &electionPacket{
		ElectionID:  ElectionID{Gen: 5, Seq: 2},
		Gen:         5,
		Coordinator: 0,
		Members:     []NodeID{0, 1, 2, 3},
		Voters:      []NodeID{0},
		From:        0,
		LeaseEnd:    20,
	}
	s.Step(RecvEvent{Node: 1, Packet: jump})
	rejects := countKind(t, s, "stale-packet-rejected")
	if rejects < 2 {
		t.Fatalf("late and skipping election packets must both be rejected, got %d", rejects)
	}
}

// 查询辅助函数对越界节点与非相邻节点返回安全零值。
func TestQueryHelpers(t *testing.T) {
	s := NewRing(4, 10, 10)
	if g := s.CurrentGeneration(99); g != 0 {
		t.Fatalf("current gen of unknown node should be 0, got %d", g)
	}
	if s.PendingRequests(99) != 0 || s.IsAlive(99) {
		t.Fatal("unknown node queries should return zero values")
	}
	// 0 与 2 在 4 节点环上不相邻，没有对应链路。
	if d := s.QueueDepth(0, 2); d != -1 {
		t.Fatalf("non-adjacent link depth should be -1, got %d", d)
	}
	if !s.IsLinkUp(0, 1) {
		t.Fatal("initial link 0-1 should be up")
	}
	if s.IsLinkUp(0, 2) {
		t.Fatal("non-adjacent link should report down")
	}
	// 后继边 3->0 初始为空队列，深度为 0。
	if d := s.QueueDepth(3, 0); d != 0 {
		t.Fatalf("3->0 is a real empty link, depth=%d want 0", d)
	}
	if PacketGeneration(NewTokenPacket(2, 1, 5, 0)) != 2 {
		t.Fatal("PacketGeneration should read token generation")
	}
	ep := &electionPacket{Gen: 3}
	if PacketGeneration(ep) != 3 {
		t.Fatal("PacketGeneration should read election generation")
	}
}

// 单节点环：节点 0 自环持权，发送后令牌直接回到自身。
func TestSingleNodeRing(t *testing.T) {
	s := NewRing(1, 10, 10)
	s.Step(RequestEvent{Node: 0})
	if got := countKind(t, s, "legal-send"); got != 1 {
		t.Fatalf("single node should send, got %d", got)
	}
	if g, hold := s.HeldTokenGeneration(0); !hold || g != 1 {
		t.Fatalf("single node should retain token via self-loop, gen=%d hold=%v", g, hold)
	}
	// 无链路可断，租期后单节点只有 1 票，N=1 时 2*1>1 成立，可独自开新一代。
	s.Step(TickEvent{Clock: 11})
	if got := countKind(t, s, "generation-opened"); got != 1 {
		t.Fatalf("single node forms strict majority of N=1, got %d openings", got)
	}
}

// 节点宕机形成两条阻挡边，把存活节点切成两段；N=5 时每段都不足严格多数，
// 因此任一侧都不能开启新一代。重启恢复连通后，完整存活环可凭多数开新代。
func TestNodeFaultPartitionElection(t *testing.T) {
	s := NewRing(5, 10, 10)
	s.Step(NodeFaultEvent{Node: 2})
	// 宕机节点两侧分别是 {0,1} 与 {3,4}，各 2 票。
	if got := len(s.component(0)); got != 2 {
		t.Fatalf("component of node 0 should have 2 alive members, got %d", got)
	}
	if got := len(s.component(3)); got != 2 {
		t.Fatalf("component of node 3 should have 2 alive members, got %d", got)
	}
	s.Step(TickEvent{Clock: 11})
	s.Step(PumpEvent{Steps: 100})
	if got := countKind(t, s, "generation-opened"); got != 0 {
		t.Fatalf("no side reaches strict majority after one crash, got %d openings", got)
	}
	if got := countKind(t, s, "election-failed"); got < 2 {
		t.Fatalf("both surviving components must record failed elections, got %d", got)
	}
	// 重启节点 2：环恢复连通，5 个存活节点满足 2*5>5，可开新一代。
	s.Step(NodeRestartEvent{Node: 2})
	s.Step(TickEvent{Clock: 12})
	s.Step(PumpEvent{Steps: 100})
	if got := countKind(t, s, "generation-opened"); got != 1 {
		t.Fatalf("reconnected ring should open one new generation, got %d", got)
	}
}

// 输出记录的 Kind/At 访问器返回稳定值。
func TestOutputAccessors(t *testing.T) {
	s := NewRing(3, 10, 10)
	s.Step(RequestEvent{Node: 0})
	var kinds []string
	for _, o := range s.Trace() {
		kinds = append(kinds, o.Kind())
		_ = o.At()
	}
	want := []string{"legal-send", "token-handover"}
	if len(kinds) != 2 || kinds[0] != want[0] || kinds[1] != want[1] {
		t.Fatalf("unexpected output kinds: %v", kinds)
	}
}

// 同样长度的多个违例前缀按字典序选择，保证报告确定可复现。
func TestEnumerateTieBreakIsDeterministic(t *testing.T) {
	base := NewRing(4, 10, 10).SaveSnapshot()
	// 两个独立的注入事件各自立即造成双持权，最短前缀长度都为 1，
	// 应稳定选择事件 ID 较小者。
	events := []CausalEvent{
		{ID: 7, Event: RecvEvent{Node: 2, Packet: NewTokenPacket(1, 7, 10, 3)}},
		{ID: 3, Event: RecvEvent{Node: 3, Packet: NewTokenPacket(1, 8, 10, 2)}},
	}
	rep, err := EnumerateInterleavings(base, events, 0)
	if err != nil {
		t.Fatalf("enumerate: %v", err)
	}
	if rep.Violating == 0 {
		t.Fatal("both injections should produce violations in some interleavings")
	}
	if rep.PrefixEventCount != 1 || rep.ShortestViolatingPrefix[0] != 3 {
		t.Fatalf("lexicographically smallest shortest prefix should start at event 3, got %v",
			rep.ShortestViolatingPrefix)
	}
}

// 交错枚举对错误的因果描述（未知前驱、自依赖、重复 ID）返回错误。
func TestEnumerateValidation(t *testing.T) {
	base := NewRing(3, 10, 10).SaveSnapshot()
	if _, err := EnumerateInterleavings(base, []CausalEvent{
		{ID: 1, Event: RequestEvent{Node: 0}, After: []int{99}},
	}, 0); err == nil {
		t.Fatal("unknown causal predecessor must error")
	}
	if _, err := EnumerateInterleavings(base, []CausalEvent{
		{ID: 1, Event: RequestEvent{Node: 0}, After: []int{1}},
	}, 0); err == nil {
		t.Fatal("self dependency must error")
	}
	if _, err := EnumerateInterleavings(base, []CausalEvent{
		{ID: 1, Event: RequestEvent{Node: 0}},
		{ID: 1, Event: RequestEvent{Node: 1}},
	}, 0); err == nil {
		t.Fatal("duplicate event id must error")
	}
}

// 交错枚举能定位 spurious-send 的最短前缀。
func TestEnumerateFindsShortestSpuriousSendPrefix(t *testing.T) {
	base := NewRing(3, 10, 10).SaveSnapshot()
	events := []CausalEvent{
		{ID: 1, Event: spuriousEvent{node: 0}},
		{ID: 2, Event: RequestEvent{Node: 1}},
	}
	rep, err := EnumerateInterleavings(base, events, 0)
	if err != nil {
		t.Fatalf("enumerate: %v", err)
	}
	if rep.ShortestViolationType != "spurious-send" || rep.PrefixEventCount != 1 {
		t.Fatalf("expected shortest spurious-send prefix of length 1, got %q len=%d",
			rep.ShortestViolationType, rep.PrefixEventCount)
	}
}

// spuriousEvent 包装测试钩子，使其满足 Event 接口用于交错枚举。
type spuriousEvent struct{ node NodeID }

func (e spuriousEvent) apply(s *Simulator) { s.DebugForceSendAttempt(e.node) }

// 枚举上限截断会在报告中标记 LimitReached。
func TestEnumerateLimitReached(t *testing.T) {
	base := NewRing(3, 10, 10).SaveSnapshot()
	var events []CausalEvent
	for i := 0; i < 5; i++ {
		events = append(events, CausalEvent{ID: i, Event: RequestEvent{Node: NodeID(i % 3)}})
	}
	// 5 个独立事件有 120 种线性化，把上限设为 10 必然截断。
	rep, err := EnumerateInterleavings(base, events, 10)
	if err != nil {
		t.Fatalf("enumerate: %v", err)
	}
	if !rep.LimitReached {
		t.Fatal("report must indicate the enumeration limit was reached")
	}
}

// 快照深拷贝与原始模拟器互不影响。
func TestSnapshotIsolation(t *testing.T) {
	s := NewRing(3, 10, 10)
	snap := s.SaveSnapshot()
	resumed := snap.Restore()
	// 修改原模拟器不影响快照恢复出的实例。
	s.Step(RequestEvent{Node: 0})
	if len(resumed.Trace()) != 0 {
		t.Fatal("snapshot restore must be isolated from later changes to the source")
	}
	// gob 往返后状态仍可恢复。
	data, err := snap.Encode()
	if err != nil {
		t.Fatalf("encode: %v", err)
	}
	dec, err := DecodeSnapshot(data)
	if err != nil {
		t.Fatalf("decode: %v", err)
	}
	if dec.N != 3 || dec.LeaseLength != 10 {
		t.Fatalf("decoded snapshot mismatch: N=%d lease=%d", dec.N, dec.LeaseLength)
	}
}
