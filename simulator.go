package ringsim

import "fmt"

// genRecord 记录每一代的开启依据，供快照与审计使用。
type genRecord struct {
	Gen         Generation
	Coordinator NodeID
	Voters      []NodeID
	LeaseEnd    int64
}

// nodeState 是单个节点的全部内存与稳定存储状态。
type nodeState struct {
	Alive         bool
	CurrentGen    Generation       // 已采纳的最新代次
	HeldToken     *tokenPacket     // 非 nil 表示正在持权
	Pending       int              // 等待发送的请求数
	NextReqSeq    int              // 本节点请求序号（1 基，单调递增）
	SeenTokens    map[TokenID]bool // 已见过的令牌，抑制同代重复令牌
	VotedElection map[ElectionID]bool
}

// linkState 是相邻节点间的双向链路：两条独立方向的 FIFO 报文队列。
// 链路断开时队列保留，用于模拟旧代缓存报文在合环时回流。
// 端点按 NodeID 归一化为 (low, high)，队列 AB 表示 low->high，BA 表示 high->low。
type linkState struct {
	Low, High NodeID
	Up        bool
	QueueAB   []Packet // low -> high
	QueueBA   []Packet // high -> low
}

// dirQueue 返回 from->to 方向队列的指针；非相邻节点返回 nil。
func (ls *linkState) dirQueue(from, to NodeID) *[]Packet {
	switch {
	case ls.Low == from && ls.High == to:
		return &ls.QueueAB
	case ls.Low == to && ls.High == from:
		return &ls.QueueBA
	default:
		return nil
	}
}

// queueDirections 按确定顺序返回两条非空方向队列的真实 (from,to)。
func (ls *linkState) queueDirections() []struct{ A, B NodeID } {
	var out []struct{ A, B NodeID }
	if len(ls.QueueAB) > 0 {
		out = append(out, struct{ A, B NodeID }{ls.Low, ls.High})
	}
	if len(ls.QueueBA) > 0 {
		out = append(out, struct{ A, B NodeID }{ls.High, ls.Low})
	}
	return out
}

func (ls *linkState) depth(from, to NodeID) int {
	q := ls.dirQueue(from, to)
	if q == nil {
		return -1
	}
	return len(*q)
}

// Simulator 是事件驱动的环网协议模拟器。
type Simulator struct {
	n           int
	nodes       map[NodeID]*nodeState
	links       map[string]*linkState
	gens        map[Generation]*genRecord
	clock       int64
	nextTok     int   // 同一代内令牌序号
	nextElec    int   // 选举尝试序号
	leaseLength int64 // 每次续租/新一代的租期长度

	trace []Output
	// EventCount 是已经处理的输入事件数（快照保留）。
	EventCount int
}

func linkKey(a, b NodeID) string {
	if a > b {
		a, b = b, a
	}
	return fmt.Sprintf("%d-%d", a, b)
}

// NewRing 构造含 N 个节点（编号 0..N-1）的环。节点 0 持有第 1 代令牌，
// 租期在 InitialLease 时钟到期，每次续租/新一代的租期长度为 LeaseLength。
func NewRing(n int, initialLease, leaseLength int64) *Simulator {
	if n < 1 || initialLease < 0 || leaseLength <= 0 {
		panic("ringsim: invalid ring parameters")
	}
	s := &Simulator{
		n:        n,
		nodes:    map[NodeID]*nodeState{},
		links:    map[string]*linkState{},
		gens:     map[Generation]*genRecord{},
		nextTok:  1,
		nextElec: 1,
	}
	s.leaseLength = leaseLength
	for i := 0; i < n; i++ {
		id := NodeID(i)
		s.nodes[id] = &nodeState{
			Alive:         true,
			CurrentGen:    1,
			SeenTokens:    map[TokenID]bool{},
			VotedElection: map[ElectionID]bool{},
			NextReqSeq:    1,
		}
	}
	// 相邻节点间建立双向链路。
	for i := 0; i < n; i++ {
		a := NodeID(i)
		b := NodeID((i + 1) % n)
		if a == b {
			continue // n==1：自环不需要链路
		}
		low, high := a, b
		if low > high {
			low, high = high, low
		}
		s.links[linkKey(a, b)] = &linkState{Low: low, High: high, Up: true}
	}
	// 第 1 代：节点 0 持权。
	firstID := TokenID{Gen: 1, Seq: 1}
	s.nextTok = 2
	s.nodes[0].HeldToken = &tokenPacket{
		Gen:      1,
		ID:       firstID,
		LeaseEnd: initialLease,
		From:     0,
	}
	s.nodes[0].SeenTokens[firstID] = true
	s.gens[1] = &genRecord{
		Gen:         1,
		Coordinator: 0,
		Voters:      nil,
		LeaseEnd:    initialLease,
	}
	return s
}

// Step 处理一个输入事件并返回新增的输出记录（也会追加到 Trace 中）。
func (s *Simulator) Step(e Event) []Output {
	start := len(s.trace)
	s.EventCount++
	e.apply(s)
	s.scanViolations()
	out := make([]Output, len(s.trace)-start)
	copy(out, s.trace[start:])
	return out
}

// Trace 返回从开始（或快照续跑点）至今的全部输出记录。
func (s *Simulator) Trace() []Output {
	out := make([]Output, len(s.trace))
	copy(out, s.trace)
	return out
}

// Clock 返回当前逻辑时钟。
func (s *Simulator) Clock() int64 { return s.clock }

// N 返回环的原始成员数（严格多数判定的分母固定为 N）。
func (s *Simulator) N() int { return s.n }

func (s *Simulator) emit(o Output) { s.trace = append(s.trace, o) }

func (s *Simulator) validNode(id NodeID) bool {
	_, ok := s.nodes[id]
	return ok
}

// succ 返回环上后继。
func (s *Simulator) succ(id NodeID) NodeID {
	return NodeID((int(id) + 1) % s.n)
}

// link 返回相邻节点的链路状态；非相邻节点返回 nil。
func (s *Simulator) link(a, b NodeID) *linkState {
	return s.links[linkKey(a, b)]
}

// firstNonEmptyQueue 按确定顺序（链路键字典序）找到第一条可立即投递的
// 非空方向队列。断链上的缓存报文不计入（等待 LinkRepair 后再回流），
// 否则 Pump 会反复选中同一条断链队列而停滞。
func (s *Simulator) firstNonEmptyQueue() (struct{ A, B NodeID }, bool) {
	keys := make([]string, 0, len(s.links))
	for k := range s.links {
		keys = append(keys, k)
	}
	// 简单插入排序，节点数通常很小。
	for i := 1; i < len(keys); i++ {
		for j := i; j > 0 && keys[j-1] > keys[j]; j-- {
			keys[j-1], keys[j] = keys[j], keys[j-1]
		}
	}
	for _, k := range keys {
		ls := s.links[k]
		if !ls.Up {
			continue
		}
		for _, dir := range ls.queueDirections() {
			return dir, true
		}
	}
	return struct{ A, B NodeID }{}, false
}

// enqueue 把报文放入 from->to 方向队列；链路必须相邻（方向由实参决定）。
func (s *Simulator) enqueue(from, to NodeID, p Packet) {
	ls := s.link(from, to)
	if ls == nil {
		return
	}
	q := ls.dirQueue(from, to)
	if q == nil {
		return
	}
	*q = append(*q, p)
}

// ---- 请求与合法发送 ----

func (s *Simulator) onRequest(id NodeID) {
	nd, ok := s.nodes[id]
	if !ok || !nd.Alive {
		return
	}
	seq := nd.NextReqSeq
	nd.NextReqSeq++
	if nd.HeldToken == nil {
		nd.Pending++
		return
	}
	s.legalSend(nd, id, seq)
	// 只有真正发生了发送，节点才把令牌交给后继。
	s.forwardTokenAfterSend(nd, id)
}

func (s *Simulator) legalSend(nd *nodeState, id NodeID, seq int) {
	tok := nd.HeldToken
	nd.Pending-- // 每服务一个请求就消耗一个排队项
	s.emit(LegalSend{
		Clock:      s.clock,
		Node:       id,
		Gen:        tok.Gen,
		TokenID:    tok.ID,
		RequestSeq: seq,
		LeaseEnd:   tok.LeaseEnd,
		Basis: fmt.Sprintf("hold token %v of current generation %d, lease end at tick %d",
			tok.ID, tok.Gen, tok.LeaseEnd),
	})
}

// forwardTokenAfterSend 在发送处理结束后把令牌交给后继。
func (s *Simulator) forwardTokenAfterSend(nd *nodeState, id NodeID) {
	if nd.HeldToken == nil {
		return
	}
	tok := nd.HeldToken
	nd.HeldToken = nil
	s.forwardToken(id, tok)
}

// forwardToken 把令牌发往后继；链路断开则报文留在（不存在的）出队路径之外——
// 这里按“断链缓存”语义：仍进入该方向队列，链路修复后可回流。
func (s *Simulator) forwardToken(from NodeID, tok *tokenPacket) {
	to := s.succ(from)
	tok.From = from
	s.emit(TokenHandover{
		Clock:   s.clock,
		From:    from,
		To:      to,
		Gen:     tok.Gen,
		TokenID: tok.ID,
	})
	// 自环（N==1）：令牌发送后直接由同一节点重新持权，不经过去重缓存。
	if from == to {
		nd := s.nodes[to]
		nd.HeldToken = tok
		return
	}
	s.enqueue(from, to, tok)
}

// ---- 收包分发 ----

func (s *Simulator) onDeliver(from, to NodeID) {
	ls := s.link(from, to)
	if ls == nil {
		return
	}
	q := ls.dirQueue(from, to)
	if q == nil || len(*q) == 0 {
		return
	}
	// 仅投递队首；若链路当前断开则保持缓存（等待修复回流）。
	if !ls.Up {
		return
	}
	p := (*q)[0]
	*q = (*q)[1:]
	s.dispatch(to, p)
}

// dispatch 是节点协议栈入口。
func (s *Simulator) dispatch(node NodeID, p Packet) {
	nd, ok := s.nodes[node]
	if !ok || !nd.Alive {
		return // 宕机节点丢弃到达报文
	}
	switch q := p.(type) {
	case *tokenPacket:
		s.onToken(nd, node, q)
	case *electionPacket:
		s.onElection(nd, node, q)
	}
}

func (s *Simulator) onToken(nd *nodeState, id NodeID, tok *tokenPacket) {
	switch {
	case tok.Gen < nd.CurrentGen:
		s.emit(StalePacketRejected{
			Clock: s.clock, Node: id, Packet: "token",
			PacketGen: tok.Gen, NodeGen: nd.CurrentGen,
			Reason: "cached token from a superseded generation returned after merge",
		})
		return
	case nd.SeenTokens[tok.ID]:
		// 同一 TokenID 的重复/迟到副本：抑制，不产生第二次持权。
		s.emit(StalePacketRejected{
			Clock: s.clock, Node: id, Packet: "token",
			PacketGen: tok.Gen, NodeGen: nd.CurrentGen,
			Reason: "duplicate token copy suppressed by token-id cache",
		})
		return
	case tok.Gen > nd.CurrentGen:
		// 多数侧开启的新一代随令牌传播到本节点。
		nd.CurrentGen = tok.Gen
		nd.HeldToken = nil
		nd.SeenTokens = map[TokenID]bool{}
		nd.VotedElection = map[ElectionID]bool{}
	default:
		// 同代且 TokenID 未见过：正常接纳（例如续租铸造，或注入的第二枚令牌）。
	}
	nd.SeenTokens[tok.ID] = true
	nd.HeldToken = tok
	if nd.Pending == 0 {
		// 没有排队请求：节点保留令牌，等待后续发送请求。
		return
	}
	// 持权期间排队的请求依次得到服务；每服务一个请求就消耗一个排队项。
	served := nd.Pending
	for k := 0; k < served; k++ {
		seq := nd.NextReqSeq
		nd.NextReqSeq++
		s.legalSend(nd, id, seq)
	}
	// 服务完毕后才把令牌交给后继。
	s.forwardTokenAfterSend(nd, id)
}

// ---- 时钟推进与选举 ----

func (s *Simulator) onTick(clock int64) {
	if clock < s.clock {
		return // 逻辑时钟只进不退
	}
	s.clock = clock
	s.runElections()
}

// component 返回 start 所在连通组件的全部成员。
//
// 令牌环是有向环（后继方向）。把每条不可通行的后继边 id->succ(id)（断链或端点
// 宕机）视为一个切割点。从每个切割点的下游节点出发，沿后继连续收集存活节点，
// 一旦下一条后继边是切割点就结束该弧；不同弧互不重叠。这样：
//   - 无切割点：整环是一个组件；
//   - 一条切割边 u->v：切成 {v,...} 与另一段 {...,u} 两个组件；
//   - 多条切割边：切成多个组件。
func (s *Simulator) component(start NodeID) []NodeID {
	if nd := s.nodes[start]; nd == nil || !nd.Alive {
		return nil
	}
	// blockedAfter[i] 为 true 表示边 NodeID(i) -> succ(i) 不可通行。
	blockedAfter := make([]bool, s.n)
	for i := 0; i < s.n; i++ {
		id := NodeID(i)
		next := s.succ(id)
		nd := s.nodes[id]
		nx := s.nodes[next]
		if nd == nil || !nd.Alive || nx == nil || !nx.Alive {
			blockedAfter[i] = true
			continue
		}
		ls := s.link(id, next)
		if ls == nil || !ls.Up {
			blockedAfter[i] = true
		}
	}
	// 无切割点：整环即一个组件。
	hasBlock := false
	for _, b := range blockedAfter {
		if b {
			hasBlock = true
			break
		}
	}
	if !hasBlock {
		out := make([]NodeID, 0, s.n)
		for i := 0; i < s.n; i++ {
			out = append(out, NodeID(i))
		}
		return out
	}
	// 把环在每个阻挡边处“剪开”。组件按沿后继方向的可达性划分：
	// 节点 x、y 同组件，当且仅当从 x 沿 Up 后继边行走、在跨过任何阻挡边之前
	// 能到达 y（两个方向都成立于同一段连续弧内）。
	//
	// 实现：rank(i) = 从固定起点 0 沿环顺序累计的“已跨过的阻挡边数”。
	// 同一段连续弧内的节点 rank 相同，rank 即组件标签。
	rank := make([]int, s.n)
	crossed := 0
	for i := 0; i < s.n; i++ {
		rank[i] = crossed
		if blockedAfter[i] {
			crossed++
		}
	}
	// 无阻挡边时所有 rank 相同（=0），自然得到整环组件。
	want := rank[int(start)]
	var arc []NodeID
	for i := 0; i < s.n; i++ {
		id := NodeID(i)
		if rank[i] != want {
			continue
		}
		if nd := s.nodes[id]; nd != nil && nd.Alive {
			arc = append(arc, id)
		}
	}
	return arc
}

func (s *Simulator) runElections() {
	visited := map[NodeID]bool{}
	for i := 0; i < s.n; i++ {
		start := NodeID(i)
		nd := s.nodes[start]
		if !nd.Alive || visited[start] {
			continue
		}
		members := s.component(start)
		for _, m := range members {
			visited[m] = true
		}
		// 组件内代次必须一致，且当前代租期已过，才允许发起选举。
		gen := nd.CurrentGen
		uniform := true
		for _, m := range members {
			if s.nodes[m].CurrentGen != gen {
				uniform = false
			}
		}
		rec := s.gens[gen]
		if rec == nil || !uniform || s.clock <= rec.LeaseEnd {
			continue
		}
		coord := members[0] // 最小 NodeID 为协调者（确定性）；start 即组件最小节点
		coordNd := s.nodes[coord]
		eid := ElectionID{Gen: gen + 1, Seq: s.nextElec}
		s.nextElec++
		coordNd.VotedElection[eid] = true
		ep := &electionPacket{
			ElectionID:  eid,
			Gen:         gen + 1,
			Coordinator: coord,
			Members:     append([]NodeID(nil), members...),
			Voters:      []NodeID{coord},
			From:        coord,
			LeaseEnd:    s.clock + s.leaseLength,
		}
		// 单节点组件：没有后继可投递，直接由协调者计票。
		if len(members) == 1 {
			s.onElection(coordNd, coord, ep)
			continue
		}
		// 协调者发起：把选举报文投递给后继，沿环收集投票，
		// 到达组件边界时由控制面送回协调者做严格多数判定。
		next := s.succ(coord)
		s.enqueue(coord, next, ep)
	}
}

func (s *Simulator) onElection(nd *nodeState, id NodeID, ep *electionPacket) {
	switch {
	case ep.Gen <= nd.CurrentGen:
		s.emit(StalePacketRejected{
			Clock: s.clock, Node: id, Packet: "election",
			PacketGen: ep.Gen, NodeGen: nd.CurrentGen,
			Reason: "late election confirmation for a known or superseded generation",
		})
		return
	case ep.Gen != nd.CurrentGen+1:
		// 跳跃代次的选举报文不予处理。
		s.emit(StalePacketRejected{
			Clock: s.clock, Node: id, Packet: "election",
			PacketGen: ep.Gen, NodeGen: nd.CurrentGen,
			Reason: "election generation skips over the node's current generation",
		})
		return
	}

	if id != ep.Coordinator {
		// 普通成员：同一选举只投一次。
		if !nd.VotedElection[ep.ElectionID] {
			nd.VotedElection[ep.ElectionID] = true
			ep.Voters = append(ep.Voters, id)
		}
		next := s.succ(id)
		// 组件边界由选举报文携带的成员表决定：当前节点是成员表最后一个成员，
		// 或后继不在成员表内 / 链路断开 / 后继宕机时，投票收集结束。
		lastMember := len(ep.Members) > 0 && ep.Members[len(ep.Members)-1] == id
		nextInView := memberOf(ep.Members, next)
		linkUp := s.nodes[next] != nil && s.nodes[next].Alive &&
			s.link(id, next) != nil && s.link(id, next).Up
		atBoundary := lastMember || !nextInView || !linkUp
		// 到达组件边界：控制面直接送回本选举的协调者计票，避免报文跨过分裂
		// 进入环的另一侧。协调者仍停留在旧代，因此绕过普通收包的代次检查。
		if atBoundary {
			ep.From = id
			s.tallyElection(s.nodes[ep.Coordinator], ep.Coordinator, ep)
			return
		}
		ep.From = id
		s.enqueue(id, next, ep)
		return
	}
	s.tallyElection(nd, id, ep)
}

// tallyElection 是协调者收回投票报文后的严格多数判定入口。
func (s *Simulator) tallyElection(nd *nodeState, id NodeID, ep *electionPacket) {
	// 协调者收回投票报文：统计并判定严格多数。
	if !memberOf(ep.Members, id) {
		s.emit(StalePacketRejected{
			Clock: s.clock, Node: id, Packet: "election",
			PacketGen: ep.Gen, NodeGen: nd.CurrentGen,
			Reason: "coordinator is not in the election membership view",
		})
		return
	}
	votes := uniqueVoters(ep.Voters)
	// 只有组件成员表中的存活节点的票有效。
	valid := 0
	for _, v := range votes {
		if memberOf(ep.Members, v) {
			valid++
		}
	}
	quorum := 2*valid > s.n
	if !quorum {
		s.emit(ElectionFailed{
			Clock:        s.clock,
			Gen:          ep.Gen,
			Coordinator:  ep.Coordinator,
			VoterCount:   valid,
			MemberCount:  len(ep.Members),
			TotalMembers: s.n,
			Reason:       fmt.Sprintf("no strict majority: %d valid votes out of %d original members", valid, s.n),
		})
		return
	}
	if s.clock <= s.gens[nd.CurrentGen].LeaseEnd {
		s.emit(ElectionFailed{
			Clock:        s.clock,
			Gen:          ep.Gen,
			Coordinator:  ep.Coordinator,
			VoterCount:   valid,
			MemberCount:  len(ep.Members),
			TotalMembers: s.n,
			Reason:       "lease of the current generation has not ended",
		})
		return
	}
	s.openGeneration(nd, ep, votes)
}

func (s *Simulator) openGeneration(coordNd *nodeState, ep *electionPacket, voters []NodeID) {
	newGen := ep.Gen
	tid := TokenID{Gen: newGen, Seq: s.nextTok}
	s.nextTok++
	tok := &tokenPacket{
		Gen:      newGen,
		ID:       tid,
		LeaseEnd: ep.LeaseEnd,
		From:     ep.Coordinator,
	}
	// 组件内成员整体迁移到新一代（成员表来自发起时的连通视图）。
	for _, m := range ep.Members {
		mNd := s.nodes[m]
		if mNd == nil || !mNd.Alive {
			continue
		}
		mNd.CurrentGen = newGen
		mNd.SeenTokens = map[TokenID]bool{}
		mNd.VotedElection = map[ElectionID]bool{}
		mNd.HeldToken = nil
	}
	coordNd.SeenTokens[tid] = true
	coordNd.HeldToken = tok
	s.gens[newGen] = &genRecord{
		Gen:         newGen,
		Coordinator: ep.Coordinator,
		Voters:      append([]NodeID(nil), voters...),
		LeaseEnd:    ep.LeaseEnd,
	}
	s.emit(GenerationOpened{
		Clock:        s.clock,
		Gen:          newGen,
		Coordinator:  ep.Coordinator,
		Voters:       append([]NodeID(nil), voters...),
		MemberCount:  len(ep.Members),
		TotalMembers: s.n,
		LeaseEnd:     ep.LeaseEnd,
		Basis: fmt.Sprintf("strict majority confirmed: %d/%d votes after lease end at tick %d",
			len(voters), s.n, s.gens[newGen-1].LeaseEnd),
	})
	// 新令牌先服务协调者排队请求，再沿环传递。
	for coordNd.Pending > 0 {
		seq := coordNd.NextReqSeq
		coordNd.NextReqSeq++
		s.legalSend(coordNd, ep.Coordinator, seq)
	}
	s.forwardTokenAfterSend(coordNd, ep.Coordinator)
}

// ---- 故障与修复 ----

func (s *Simulator) onLinkFault(a, b NodeID) {
	if !s.validNode(a) || !s.validNode(b) {
		return
	}
	ls := s.link(a, b)
	if ls == nil {
		return // 仅相邻链路存在
	}
	ls.Up = false // 队列保留：模拟链路上缓存的旧代报文
}

func (s *Simulator) onLinkRepair(a, b NodeID) {
	if !s.validNode(a) || !s.validNode(b) {
		return
	}
	ls := s.link(a, b)
	if ls == nil {
		return
	}
	ls.Up = true
	// 合环后两个方向缓存的报文会回流；若某端正持权且后继在对端则立即转交。
	for _, pair := range [][2]NodeID{{a, b}, {b, a}} {
		from, to := pair[0], pair[1]
		nd := s.nodes[from]
		if nd.Alive && nd.HeldToken != nil && s.succ(from) == to {
			tok := nd.HeldToken
			nd.HeldToken = nil
			s.forwardToken(from, tok)
		}
	}
}

func (s *Simulator) onNodeFault(id NodeID) {
	nd, ok := s.nodes[id]
	if !ok || !nd.Alive {
		return
	}
	nd.Alive = false
	nd.HeldToken = nil // 内存中的令牌丢失
	nd.Pending = 0
	nd.SeenTokens = map[TokenID]bool{}
	nd.VotedElection = map[ElectionID]bool{}
	// 相邻链路方向队列中的在途报文一并丢失。
	for _, nb := range []NodeID{NodeID((int(id) - 1 + s.n) % s.n), s.succ(id)} {
		if id == nb {
			continue
		}
		if ls := s.link(id, nb); ls != nil {
			if q := ls.dirQueue(id, nb); q != nil {
				*q = nil
			}
			if q := ls.dirQueue(nb, id); q != nil {
				*q = nil
			}
		}
	}
}

func (s *Simulator) onNodeRestart(id NodeID) {
	nd, ok := s.nodes[id]
	if !ok || nd.Alive {
		return
	}
	nd.Alive = true
	nd.HeldToken = nil
	nd.Pending = 0
	nd.SeenTokens = map[TokenID]bool{}
	nd.VotedElection = map[ElectionID]bool{}
	// CurrentGen 作为稳定存储保留；链路状态本身不改动。
}

// ---- 违例检测 ----

func (s *Simulator) scanViolations() {
	if s.hasViolation() {
		return
	}
	// 双持权：同一代有两个及以上存活节点同时持有令牌。
	holders := map[Generation][]NodeID{}
	for i := 0; i < s.n; i++ {
		id := NodeID(i)
		nd := s.nodes[id]
		if nd.Alive && nd.HeldToken != nil {
			g := nd.HeldToken.Gen
			holders[g] = append(holders[g], id)
		}
	}
	for g, hs := range holders {
		if len(hs) >= 2 {
			s.emit(Violation{
				Clock:      s.clock,
				Type:       "dual-hold",
				Detail:     fmt.Sprintf("two or more alive nodes hold tokens of generation %d simultaneously", g),
				Nodes:      append([]NodeID(nil), hs...),
				EventIndex: s.EventCount,
			})
			return
		}
	}
}

func (s *Simulator) hasViolation() bool {
	for _, o := range s.trace {
		if v, ok := o.(Violation); ok {
			_ = v
			return true
		}
	}
	return false
}

// DebugForceSendAttempt 是测试钩子：模拟节点在没有排队请求时仍尝试发送。
// 若节点当前持权，记录 spurious-send 违例（正常协议路径不会出现该调用）。
func (s *Simulator) DebugForceSendAttempt(id NodeID) {
	nd, ok := s.nodes[id]
	if !ok || !nd.Alive || nd.HeldToken == nil {
		return
	}
	if s.hasViolation() {
		return
	}
	s.emit(Violation{
		Clock:      s.clock,
		Type:       "spurious-send",
		Detail:     fmt.Sprintf("node %d sent while its request queue was empty", id),
		Nodes:      []NodeID{id},
		EventIndex: s.EventCount,
	})
}

func memberOf(set []NodeID, id NodeID) bool {
	for _, x := range set {
		if x == id {
			return true
		}
	}
	return false
}

func uniqueVoters(in []NodeID) []NodeID {
	seen := map[NodeID]bool{}
	var out []NodeID
	for _, v := range in {
		if !seen[v] {
			seen[v] = true
			out = append(out, v)
		}
	}
	for i := 1; i < len(out); i++ {
		for j := i; j > 0 && out[j-1] > out[j]; j-- {
			out[j-1], out[j] = out[j], out[j-1]
		}
	}
	return out
}
