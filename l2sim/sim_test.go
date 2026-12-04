package l2sim

import (
	"math/rand"
	"testing"
)

// ---- 测试辅助函数 -----------------------------------------------------------

func must(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
}

func wantErr(t *testing.T, err error) {
	t.Helper()
	if err == nil {
		t.Fatalf("expected error, got nil")
	}
}

func findPort(t *testing.T, s *Sim, b BridgeID, p PortID) PortView {
	t.Helper()
	for _, v := range s.Ports() {
		if v.Bridge == b && v.Port == p {
			return v
		}
	}
	t.Fatalf("port %d/%d not found", b, p)
	return PortView{}
}

// bothForwarding 判断一条桥间链路两端是否都处于转发。
func bothForwarding(s *Sim, id LinkID) bool {
	l := s.links[id]
	pa := s.bridges[l.aBridge].ports[l.aPort]
	pb := s.bridges[l.bBridge].ports[l.bPort]
	return pa.state == StateForwarding && pb.state == StateForwarding
}

func assertNoCycle(t *testing.T, s *Sim, phase string) {
	t.Helper()
	if s.HasCycle() {
		t.Fatalf("cycle detected at phase %q, forwarding edges=%v\n%s",
			phase, s.ForwardingEdges(), s.Snapshot())
	}
}

// assertComponentRoots 断言每个物理连通分量内所有桥的根都是分量内最小桥编号。
func assertComponentRoots(t *testing.T, s *Sim) {
	t.Helper()
	adj := map[BridgeID]map[BridgeID]bool{}
	for _, l := range s.links {
		if l.edge || !l.up {
			continue
		}
		if adj[l.aBridge] == nil {
			adj[l.aBridge] = map[BridgeID]bool{}
		}
		if adj[l.bBridge] == nil {
			adj[l.bBridge] = map[BridgeID]bool{}
		}
		adj[l.aBridge][l.bBridge] = true
		adj[l.bBridge][l.aBridge] = true
	}
	seen := map[BridgeID]bool{}
	for start := range s.bridges {
		if seen[start] {
			continue
		}
		component := []BridgeID{}
		stack := []BridgeID{start}
		minID := start
		for len(stack) > 0 {
			cur := stack[len(stack)-1]
			stack = stack[:len(stack)-1]
			if seen[cur] {
				continue
			}
			seen[cur] = true
			component = append(component, cur)
			if cur < minID {
				minID = cur
			}
			for nb := range adj[cur] {
				if !seen[nb] {
					stack = append(stack, nb)
				}
			}
		}
		for _, b := range component {
			if got := s.RootOf(b); got != minID {
				t.Fatalf("bridge %d in component rooted at %d: want root %d, got %d\n%s",
					b, minID, minID, got, s.Snapshot())
			}
		}
	}
}

// drainChecked 排空队列，每处理一步都检查转发图无环。
func drainChecked(t *testing.T, s *Sim, label string) {
	t.Helper()
	for s.PendingLen() > 0 {
		_, err := s.Step()
		if err != nil {
			t.Fatalf("%s: step error: %v", label, err)
		}
		assertNoCycle(t, s, label)
	}
}

func newBridges(t *testing.T, s *Sim, ids ...BridgeID) {
	t.Helper()
	for _, id := range ids {
		must(t, s.AddBridge(id))
	}
}

// ---- 单元测试 ---------------------------------------------------------------

func TestVectorOrdering(t *testing.T) {
	cases := []struct {
		a, b Vector
		want bool
	}{
		{Vector{Root: 1}, Vector{Root: 2}, true},                    // 根编号优先
		{Vector{Root: 1, Cost: 9}, Vector{Root: 1, Cost: 10}, true}, // 根相同比代价
		{Vector{Root: 1, Cost: 5, Sender: 2}, Vector{Root: 1, Cost: 5, Sender: 3}, true},
		{Vector{Root: 1, Cost: 5, Sender: 2, Port: 1},
			Vector{Root: 1, Cost: 5, Sender: 2, Port: 2}, true}, // 最后比端口
		{Vector{Root: 2}, Vector{Root: 1}, false},
		{Vector{Root: 1, Cost: 5, Sender: 2, Port: 1},
			Vector{Root: 1, Cost: 5, Sender: 2, Port: 1}, false}, // 完全相等不算 Less
	}
	for i, c := range cases {
		if got := c.a.Less(c.b); got != c.want {
			t.Fatalf("case %d: Less=%v want %v", i, got, c.want)
		}
	}
}

func TestTwoBridgeHandshakeStepByStep(t *testing.T) {
	s := New()
	newBridges(t, s, 0, 1)
	l, err := s.Connect(0, 1, 1, 1, 10)
	must(t, err)
	must(t, s.LinkUp(l))

	// 启用瞬间：两端都发起 Proposal，链路尚不能转发。
	if s.PendingLen() != 2 {
		t.Fatalf("want 2 queued proposals, got %d (%v)", s.PendingLen(), s.Pending())
	}
	if bothForwarding(s, l) {
		t.Fatal("link must not forward before agreement completes")
	}
	assertNoCycle(t, s, "link-up")

	// 第一步：B0 的提议到达 B1，B1 同步后回 Agreement 并先进入转发（单边）。
	desc, err := s.Step()
	must(t, err)
	if desc == "" {
		t.Fatal("empty step description")
	}
	pv1 := findPort(t, s, 1, 1)
	if pv1.Role != RoleRoot || pv1.State != StateForwarding {
		t.Fatalf("B1 port want RP/FORWARDING, got %s/%s", pv1.Role, pv1.State)
	}
	pv0 := findPort(t, s, 0, 1)
	if pv0.State != StateDiscarding {
		t.Fatalf("B0 DP must stay discarding before agreement, got %s", pv0.State)
	}
	assertNoCycle(t, s, "after-first-proposal")

	// 第二步：B1 的反向提议到达 B0，内容更差，不改变 B0 的指定地位。
	must(t, drainStep(s))
	pv0 = findPort(t, s, 0, 1)
	if pv0.Role != RoleDesignated || pv0.State != StateDiscarding {
		t.Fatalf("B0 should remain DP/DISCARDING, got %s/%s", pv0.Role, pv0.State)
	}
	// 第三步：带轮号的 Agreement 到达 B0，链路双向转发。
	must(t, drainStep(s))
	if !bothForwarding(s, l) {
		t.Fatalf("link should forward after agreement\n%s", s.Snapshot())
	}
	if s.PendingLen() != 0 {
		t.Fatalf("queue should be drained, got %v", s.Pending())
	}
	assertNoCycle(t, s, "converged")
	assertComponentRoots(t, s)
	if st := s.Stats(); st.StaleAck != 0 || st.Dropped != 0 {
		t.Fatalf("unexpected stats: %+v", st)
	}
}

func drainStep(s *Sim) error {
	_, err := s.Step()
	return err
}

func TestEdgePortImmediateForwarding(t *testing.T) {
	s := New()
	newBridges(t, s, 0, 1)
	el, err := s.AddEdgePort(0, 9)
	must(t, err)
	l, err := s.Connect(0, 1, 1, 1, 4)
	must(t, err)

	// 边缘端口在任何协议消息之前就处于转发。
	ep := findPort(t, s, 0, 9)
	if !ep.Edge || ep.Role != RoleDesignated || ep.State != StateForwarding {
		t.Fatalf("edge port wrong state: %+v", ep)
	}
	edges := s.ForwardingEdges()
	if len(edges) != 1 || !edges[0].Edge || edges[0].Peer != -1 {
		t.Fatalf("want one edge forwarding entry, got %+v", edges)
	}

	must(t, s.LinkUp(l))
	drainChecked(t, s, "edge-converge")
	// 桥间接管后，边缘端口仍稳定转发且不参与回环检测。
	ep = findPort(t, s, 0, 9)
	if ep.State != StateForwarding {
		t.Fatalf("edge port stopped forwarding: %s", ep.State)
	}
	if s.HasCycle() {
		t.Fatal("edge ports must never form a bridge cycle")
	}
	found := false
	for _, e := range s.ForwardingEdges() {
		if e.Link == el && e.Edge {
			found = true
		}
	}
	if !found {
		t.Fatal("edge link missing from forwarding edges")
	}
}

func TestTieBreakByBridgeAndPortID(t *testing.T) {
	s := New()
	newBridges(t, s, 0, 1)
	// B0 通告自身为根(代价0)，B1 同理：逐段比较下 B0 的通告更优，
	// B0 端口保持指定角色，B1 端口成为根端口，链路只能有一侧指定。
	l, err := s.Connect(0, 1, 1, 1, 1)
	must(t, err)
	must(t, s.LinkUp(l))
	drainChecked(t, s, "tie")

	dp := findPort(t, s, 0, 1)
	rp := findPort(t, s, 1, 1)
	if dp.Role != RoleDesignated || rp.Role != RoleRoot {
		t.Fatalf("tie break wrong: B0=%s B1=%s", dp.Role, rp.Role)
	}
	if !bothForwarding(s, l) {
		t.Fatal("handshake should complete on the winning segment")
	}

	// 构造真正的同向量决胜：两台非根桥经相同代价收到同一个根，
	// 在二者之间的段上通告完全相同的向量，发送桥编号小者赢得指定角色。
	s2 := New()
	newBridges(t, s2, 0, 1, 2)
	l01, err := s2.Connect(0, 1, 1, 1, 5)
	must(t, err)
	l02, err := s2.Connect(0, 2, 2, 1, 5)
	must(t, err)
	l12, err := s2.Connect(1, 2, 2, 2, 50)
	must(t, err)
	must(t, s2.LinkUp(l01))
	drainChecked(t, s2, "tie2-l01")
	must(t, s2.LinkUp(l02))
	drainChecked(t, s2, "tie2-l02")
	must(t, s2.LinkUp(l12))
	drainChecked(t, s2, "tie2-l12")
	b1 := findPort(t, s2, 1, 2)
	b2 := findPort(t, s2, 2, 2)
	if b1.Role != RoleDesignated || b2.Role != RoleAlternate {
		t.Fatalf("equal-vector tie wrong: B1=%s B2=%s", b1.Role, b2.Role)
	}
	if b2.State != StateDiscarding {
		t.Fatalf("losing port must discard, got %s", b2.State)
	}
	assertNoCycle(t, s2, "tie2")
	assertComponentRoots(t, s2)
}

func TestLineTopologyFailover(t *testing.T) {
	s := New()
	newBridges(t, s, 0, 1, 2)
	l01, err := s.Connect(0, 1, 1, 1, 5)
	must(t, err)
	l12, err := s.Connect(1, 2, 2, 2, 5)
	must(t, err)
	must(t, s.LinkUp(l01))
	drainChecked(t, s, "l01-up")
	must(t, s.LinkUp(l12))
	drainChecked(t, s, "l12-up")
	assertComponentRoots(t, s)

	// 断开根链路：分量 {1,2} 应立刻重选到分量内最小根 1，全程无环。
	must(t, s.LinkDown(l01))
	if bothForwarding(s, l01) {
		t.Fatal("downed link still forwarding")
	}
	drainChecked(t, s, "after-failover")
	if s.RootOf(1) != 1 || s.RootOf(2) != 1 {
		t.Fatalf("component root wrong: r1=%d r2=%d", s.RootOf(1), s.RootOf(2))
	}
	if !bothForwarding(s, l12) {
		t.Fatal("surviving link should forward")
	}

	// 恢复链路后重新收敛回全局最小根 0。
	must(t, s.LinkUp(l01))
	drainChecked(t, s, "reconnect")
	assertComponentRoots(t, s)
	if !bothForwarding(s, l01) || !bothForwarding(s, l12) {
		t.Fatalf("both links should forward after recovery\n%s", s.Snapshot())
	}
}

func TestExpiryAndStaleExpireGeneration(t *testing.T) {
	t.Run("stale expire event is rejected", func(t *testing.T) {
		s := New()
		newBridges(t, s, 0, 1)
		l01, err := s.Connect(0, 1, 1, 1, 1)
		must(t, err)
		must(t, s.LinkUp(l01))
		drainChecked(t, s, "converge")

		// 记录当前通告代次，然后让一条新通告（Tick 的 Hello）到达，
		// 端口通告代次被推进；再以“旧代次”安排过期事件，模拟在途的
		// 旧过期事件，它触发时必须因代次不匹配而作废。
		oldGen := s.bridges[1].ports[1].infoGen
		s.Tick()
		drainChecked(t, s, "refreshing-hello")
		must(t, s.scheduleExpireGen(1, 1, oldGen))
		beforeRejected := s.Stats().Rejected
		beforeExpired := s.Stats().Expired
		drainChecked(t, s, "stale-expire")
		if s.Stats().Rejected != beforeRejected+1 {
			t.Fatalf("stale expire should be rejected once, stats=%+v", s.Stats())
		}
		if s.Stats().Expired != beforeExpired {
			t.Fatalf("no real expiry should have fired, stats=%+v", s.Stats())
		}
		rp := findPort(t, s, 1, 1)
		if rp.Role != RoleRoot || rp.State != StateForwarding {
			t.Fatalf("fresh info must survive stale expire, got %s/%s", rp.Role, rp.State)
		}
	})

	t.Run("real expiry promotes alternate path", func(t *testing.T) {
		s := New()
		newBridges(t, s, 0, 1, 2)
		// 菱形：0-1 与 1-2 代价 1，直连 0-2 代价 100。
		l01, err := s.Connect(0, 1, 1, 1, 1)
		must(t, err)
		l12, err := s.Connect(1, 2, 2, 1, 1)
		must(t, err)
		l02, err := s.Connect(0, 2, 2, 2, 100)
		must(t, err)
		must(t, s.LinkUp(l01))
		drainChecked(t, s, "e-l01")
		must(t, s.LinkUp(l12))
		drainChecked(t, s, "e-l12")
		must(t, s.LinkUp(l02))
		drainChecked(t, s, "e-l02")

		// B2 经 B1 到根（代价 2），直连端口为替代。
		rp := findPort(t, s, 2, 1)
		alt := findPort(t, s, 2, 2)
		if rp.Role != RoleRoot || alt.Role != RoleAlternate {
			t.Fatalf("want RP via B1 and ALT to B0, got %s and %s", rp.Role, alt.Role)
		}

		// 真正的过期：B2 失去经 B1 的通告，替代路径提升为新根端口。
		expiredBefore := s.Stats().Expired
		must(t, s.ScheduleExpire(2, 1))
		drainChecked(t, s, "real-expire")
		if s.Stats().Expired != expiredBefore+1 {
			t.Fatalf("expire should fire once, stats=%+v", s.Stats())
		}
		newRP := findPort(t, s, 2, 2)
		if newRP.Role != RoleRoot || newRP.State != StateForwarding {
			t.Fatalf("direct link should become RP/FORWARDING, got %s/%s",
				newRP.Role, newRP.State)
		}
		assertNoCycle(t, s, "post-expire")
		assertComponentRoots(t, s)
	})
}

// TestStaleAckWhileRootPathChanges 是题面要求的核心交错场景：
// 最优根路径在确认途中再换一次，陈旧应答到达后转发图仍无环。
func TestStaleAckWhileRootPathChanges(t *testing.T) {
	s := New()
	newBridges(t, s, 0, 1, 2)
	l01, err := s.Connect(0, 1, 1, 1, 100)
	must(t, err)
	l12, err := s.Connect(1, 2, 2, 1, 100)
	must(t, err)
	// 备用直连，先断开。
	l02, err := s.Connect(0, 2, 2, 2, 5)
	must(t, err)

	must(t, s.LinkUp(l01))
	drainChecked(t, s, "stage-l01")
	must(t, s.LinkUp(l12))

	// 处理第一个提议（B1→B2）：B2 选出根端口并回 A(r1)，此时 A 还在队列里。
	if _, err := s.Step(); err != nil {
		t.Fatal(err)
	}
	assertNoCycle(t, s, "proposal-acked-in-flight")
	if s.PendingLen() < 2 {
		t.Fatalf("expected reverse proposal + in-flight ack, got %v", s.Pending())
	}

	// 确认途中让最优根路径再换一次：B1 到根的代价从 100 降到 8，
	// B1 在 l12 上的通告向量变化，发起第 2 轮提议，使 A(r1) 变成陈旧应答。
	must(t, s.SetCost(l01, 8))
	statsBefore := s.Stats()

	// 逐条排空，每一步都验证转发图无环。
	var sawStale bool
	for s.PendingLen() > 0 {
		desc, err := s.Step()
		if err != nil {
			t.Fatal(err)
		}
		assertNoCycle(t, s, "cost-change-drain: "+desc)
		if s.Stats().StaleAck > statsBefore.StaleAck {
			sawStale = true
		}
	}
	if !sawStale {
		t.Fatalf("stale ack was never rejected, stats=%+v", s.Stats())
	}
	// B1 侧在陈旧应答期间不得转发；只有新一轮握手成功后才双向转发。
	if !bothForwarding(s, l12) {
		t.Fatalf("l12 should converge after fresh handshake\n%s", s.Snapshot())
	}

	// 再启用更优直连路径，根路径第二次重选。
	must(t, s.LinkUp(l02))
	drainChecked(t, s, "direct-link-up")
	assertComponentRoots(t, s)
	if s.HasCycle() {
		t.Fatal("cycle after second root-path change")
	}
	// 新树：B1 经 l01 到根；B2 经代价 5 的直连到根；l12 两端都不再转发。
	if !bothForwarding(s, l01) || !bothForwarding(s, l02) {
		t.Fatalf("expected l01 and l02 forwarding\n%s", s.Snapshot())
	}
	b1p2 := findPort(t, s, 1, 2)
	b2p1 := findPort(t, s, 2, 1)
	if b1p2.State == StateForwarding || b2p1.State == StateForwarding {
		t.Fatalf("l12 must be fully blocked in new tree, got B1=%s B2=%s",
			b1p2.State, b2p1.State)
	}

	// 再断开新根路径，验证替代路径重新接管且全程无环。
	must(t, s.LinkDown(l02))
	drainChecked(t, s, "direct-link-down")
	assertNoCycle(t, s, "failover")
	assertComponentRoots(t, s)
	if !bothForwarding(s, l12) {
		t.Fatalf("l12 should take over after l02 failure\n%s", s.Snapshot())
	}
}

func TestPartitionReconnect(t *testing.T) {
	s := New()
	newBridges(t, s, 0, 1, 2, 3)
	l01, err := s.Connect(0, 1, 1, 1, 2)
	must(t, err)
	l23, err := s.Connect(2, 3, 3, 1, 2)
	must(t, err)
	l12, err := s.Connect(1, 2, 2, 2, 2)
	must(t, err)
	must(t, s.LinkUp(l01))
	must(t, s.LinkUp(l23))
	drainChecked(t, s, "partition-init")

	// 两个物理分量各自选最小根。
	assertComponentRoots(t, s)
	if s.RootOf(0) != 0 || s.RootOf(1) != 0 || s.RootOf(2) != 2 || s.RootOf(3) != 2 {
		t.Fatalf("partition roots wrong: %d %d %d %d", s.RootOf(0), s.RootOf(1), s.RootOf(2), s.RootOf(3))
	}

	// 合并分量并收敛到全局最小根 0。
	must(t, s.LinkUp(l12))
	drainChecked(t, s, "merge")
	assertComponentRoots(t, s)
	if s.HasCycle() {
		t.Fatal("cycle after merge")
	}
}

func TestQueueControlAndDroppedMessages(t *testing.T) {
	s := New()
	newBridges(t, s, 0, 1)
	l, err := s.Connect(0, 1, 1, 1, 3)
	must(t, err)
	if _, err := s.Step(); err == nil {
		t.Fatal("Step on empty queue should error")
	}
	must(t, s.LinkUp(l))
	if s.PendingLen() != 2 {
		t.Fatalf("want 2 pending, got %d", s.PendingLen())
	}
	// 链路断开后，在途消息到达时全部丢弃，不产生任何状态变化。
	must(t, s.LinkDown(l))
	n := s.Drain()
	if n != 2 {
		t.Fatalf("want 2 drained events, got %d", n)
	}
	if st := s.Stats(); st.Dropped != 2 {
		t.Fatalf("want 2 dropped, stats=%+v", st)
	}
	if s.PendingLen() != 0 {
		t.Fatal("queue not empty")
	}
}

func TestInputValidation(t *testing.T) {
	s := New()
	must(t, s.AddBridge(0))
	wantErr(t, s.AddBridge(0))
	_, err := s.Connect(0, 1, 9, 1, 1)
	wantErr(t, err)
	must(t, s.AddBridge(1))
	_, err = s.Connect(0, 1, 1, 1, 0)
	wantErr(t, err)
	l, err := s.Connect(0, 1, 1, 1, 5)
	must(t, err)
	wantErr(t, s.SetCost(l, -1))
	wantErr(t, s.LinkUp(LinkID(99)))
	wantErr(t, s.LinkDown(LinkID(99)))
	wantErr(t, s.ScheduleExpire(9, 9))
	el, err := s.AddEdgePort(0, 7)
	must(t, err)
	wantErr(t, s.SetCost(el, 3))
	_, err = s.AddEdgePort(0, 7)
	wantErr(t, err)
}

// TestRandomMeshNoCycleAtEveryStep 用固定随机种子构造密集拓扑，
// 交错执行启用/断链/代价变更，逐步断言无环，排尽后断言分量根正确。
func TestRandomMeshNoCycleAtEveryStep(t *testing.T) {
	const n = 6
	rng := rand.New(rand.NewSource(42))
	s := New()
	ids := make([]BridgeID, n)
	for i := 0; i < n; i++ {
		ids[i] = BridgeID(i)
		must(t, s.AddBridge(ids[i]))
	}
	type conn struct {
		link LinkID
		up   bool
	}
	var conns []conn
	port := map[BridgeID]PortID{}
	for i := 0; i < n; i++ {
		for j := i + 1; j < n; j++ {
			pi := port[ids[i]] + 1
			pj := port[ids[j]] + 1
			port[ids[i]], port[ids[j]] = pi, pj
			cost := 1 + rng.Intn(20)
			l, err := s.Connect(ids[i], pi, ids[j], pj, cost)
			must(t, err)
			conns = append(conns, conn{link: l})
		}
	}

	apply := func(op string) {
		t.Helper()
		c := conns[rng.Intn(len(conns))]
		l := s.links[c.link]
		switch rng.Intn(3) {
		case 0:
			if !l.up {
				must(t, s.LinkUp(c.link))
				c.up = true
			}
		case 1:
			if l.up {
				must(t, s.LinkDown(c.link))
				c.up = false
			}
		case 2:
			if l.up {
				must(t, s.SetCost(c.link, 1+rng.Intn(20)))
			}
		}
		// 每次拓扑扰动后只推进有限步，制造大量中间交错状态。
		for k := 0; k < 3 && s.PendingLen() > 0; k++ {
			_, err := s.Step()
			must(t, err)
			assertNoCycle(t, s, "mesh "+op)
		}
	}
	for round := 0; round < 200; round++ {
		apply("random-op")
	}
	drainChecked(t, s, "mesh-final-drain")
	assertComponentRoots(t, s)

	// 最终再让所有链路恢复一次，验证全网连通时收敛到唯一最小根 0。
	for _, c := range conns {
		if !s.links[c.link].up {
			must(t, s.LinkUp(c.link))
		}
	}
	drainChecked(t, s, "mesh-all-up")
	assertComponentRoots(t, s)
	for _, b := range ids {
		if s.RootOf(b) != 0 {
			t.Fatalf("bridge %d root=%d, want 0", b, s.RootOf(b))
		}
	}
}
