// Package l2sim 实现一个小型二层交换域的简化 RSTP 仿真。
//
// 每个桥按“根编号、累计端口代价、发送桥编号、发送端口编号”的字典序比较
// 收到的通告（见 Vector.Less），据此选出根端口(RP)与各链路段的指定端口(DP)。
//
// 新的桥间转发边启用前使用 Proposal/Agreement 同步握手机制：提议方先把可能
// 冲突的旧下游停止转发（Sync），由对端带回带提议轮号的确认（Agreement），只有
// 轮号与当前提议一致才允许进入转发。边缘端口不参与握手，立即可转发。
//
// 所有通告、过期、确认都进入一个可控的 FIFO 消息队列，外部可按步推进、
// 检查待处理事件，并在每一步后读取当前实际转发边集合。
package l2sim

import (
	"errors"
	"fmt"
	"sort"
)

// ---- 基础类型 ---------------------------------------------------------------

// BridgeID 是桥的编号，编号越小根优先级越高。
type BridgeID int

// PortID 是桥内端口编号，编号越小在同代价比较中越优先。
type PortID int

// LinkID 标识一条连接两个桥端口（或一个桥端口与主机）的链路。
type LinkID int

// Role 是端口角色。
type Role int

const (
	RoleUnknown    Role = 0
	RoleRoot       Role = 1 // 根端口：本桥通往根的端口
	RoleDesignated Role = 2 // 指定端口：本桥在该段上通告最优
	RoleAlternate  Role = 3 // 替代端口：被更优通告压制，丢弃转发
)

func (r Role) String() string {
	switch r {
	case RoleRoot:
		return "RP"
	case RoleDesignated:
		return "DP"
	case RoleAlternate:
		return "ALT"
	default:
		return "UNKNOWN"
	}
}

// State 是端口转发状态。
type State int

const (
	StateDiscarding State = 0 // 丢弃：不转发用户数据
	StateForwarding State = 1 // 转发：实际转发边
)

func (s State) String() string {
	if s == StateForwarding {
		return "FORWARDING"
	}
	return "DISCARDING"
}

// Kind 区分 BPDU 消息的用途。
type Kind int

const (
	KindProposal  Kind = 1 // 提议：携带通告，要求对端同步
	KindAgreement Kind = 2 // 同步确认：回带提议轮号
	KindHello     Kind = 3 // 普通通告：不要求同步
)

func (k Kind) String() string {
	switch k {
	case KindProposal:
		return "PROPOSAL"
	case KindAgreement:
		return "AGREEMENT"
	default:
		return "HELLO"
	}
}

// Vector 是一个通告的比较向量，按以下顺序字典序比较：
//
//	根编号 Root、累计端口代价 Cost、发送桥编号 Sender、发送端口编号 Port
type Vector struct {
	Root   BridgeID // 通告中的根桥编号
	Cost   int      // 到根的累计端口代价
	Sender BridgeID // 发送桥编号
	Port   PortID   // 发送端口编号
}

// Less 按题面给定的顺序比较两个通告。
func (v Vector) Less(o Vector) bool {
	if v.Root != o.Root {
		return v.Root < o.Root
	}
	if v.Cost != o.Cost {
		return v.Cost < o.Cost
	}
	if v.Sender != o.Sender {
		return v.Sender < o.Sender
	}
	return v.Port < o.Port
}

func (v Vector) equal(o Vector) bool { return v == o }

// BPDU 是链路上传递的一条桥协议消息（创建后内容不可变）。
type BPDU struct {
	Kind       Kind     // 消息用途
	Vector     Vector   // 发送方的根向量（发送端口视角）
	Round      int      // 提议轮号（Agreement 回带对应 Proposal 的轮号）
	FromLink   LinkID   // 所属链路
	FromBridge BridgeID // 发送桥
	FromPort   PortID   // 发送端口
}

func (b BPDU) String() string {
	return fmt.Sprintf("BPDU<%s root=%d cost=%d sender=%d port=%d round=%d link=%d>",
		b.Kind, b.Vector.Root, b.Vector.Cost, b.Vector.Sender, b.Vector.Port, b.Round, b.FromLink)
}

// ---- 内部端口与链路结构 ------------------------------------------------------

// portInfo 保存端口当前保存的对端通告及同步握手状态。
type portInfo struct {
	role    Role
	state   State
	edge    bool
	link    LinkID
	enabled bool // 链路是否处于连接状态

	hasInfo   bool   // 是否持有对端通告
	info      Vector // 最近收到的对端通告
	infoGen   int    // 通告代次：断链或收到新通告时代次变化，使旧过期事件失效
	infoRound int    // 最近消息携带的提议轮号

	// 本端口作为指定端口发起的最近一次提议轮号与对应向量；
	// 只有轮号、向量都匹配的 Agreement 才能让端口进入转发。
	proposeRound   int
	proposedVector Vector
	// 本端口作为根端口时，已经同步确认过的对端提议轮号。
	syncedRound int
}

type bridge struct {
	id    BridgeID
	ports map[PortID]*portInfo
}

// link 是两个桥端口之间的点到点链路（边缘链路只有一端）。
type link struct {
	id      LinkID
	aBridge BridgeID
	aPort   PortID
	bBridge BridgeID
	bPort   PortID
	edge    bool // 边缘链路：对端是主机，没有第二个桥
	up      bool
	cost    int
}

// event 是消息队列中的一个可控事件。
type event struct {
	bpdu   *BPDU // 消息类事件
	expire bool  // 过期类事件
	link   LinkID
	gen    int      // 过期事件对应的通告代次
	bridge BridgeID // 过期事件所属桥
	port   PortID   // 过期事件所属端口
	step   int      // 入队时的逻辑步，仅用于展示
}

func (e event) String() string {
	if e.expire {
		return fmt.Sprintf("EXPIRE<link=%d bridge=%d port=%d gen=%d>", e.link, e.bridge, e.port, e.gen)
	}
	return e.bpdu.String()
}

// Stats 汇总仿真处理计数，便于测试断言陈旧确认确实被丢弃。
type Stats struct {
	Processed int // 正常处理的消息数
	Dropped   int // 因链路断开而丢弃的消息数
	Expired   int // 触发的通告过期次数
	StaleAck  int // 轮号/向量不匹配、被拒绝的陈旧确认数
	Rejected  int // 代次不匹配而失效的过期事件数
}

// Sim 是整个交换域仿真器。
type Sim struct {
	bridges map[BridgeID]*bridge
	links   map[LinkID]*link
	queue   []*event
	step    int
	stats   Stats
}

// New 创建一个空仿真器。
func New() *Sim {
	return &Sim{
		bridges: make(map[BridgeID]*bridge),
		links:   make(map[LinkID]*link),
	}
}

// ---- 构造 API ---------------------------------------------------------------

// AddBridge 加入一个编号为 id 的桥。
func (s *Sim) AddBridge(id BridgeID) error {
	if _, ok := s.bridges[id]; ok {
		return fmt.Errorf("bridge %d already exists", id)
	}
	s.bridges[id] = &bridge{id: id, ports: make(map[PortID]*portInfo)}
	return nil
}

// AddEdgePort 在指定桥上增加一个边缘端口，立即进入转发。
// 返回系统分配的链路 id（边缘链路仅用于展示转发边）。
func (s *Sim) AddEdgePort(b BridgeID, p PortID) (LinkID, error) {
	br, ok := s.bridges[b]
	if !ok {
		return 0, fmt.Errorf("unknown bridge %d", b)
	}
	if _, ok := br.ports[p]; ok {
		return 0, fmt.Errorf("port %d/%d already exists", b, p)
	}
	id := LinkID(len(s.links))
	pi := &portInfo{
		role:    RoleDesignated,
		state:   StateForwarding, // 边缘端口可立即转发
		edge:    true,
		link:    id,
		enabled: true,
	}
	br.ports[p] = pi
	s.links[id] = &link{id: id, aBridge: b, aPort: p, edge: true, up: true}
	return id, nil
}

// Connect 在两个桥端口之间建立一条当前断开的链路，代价为 cost（必须为正）。
// 链路需要随后显式调用 LinkUp 才会参与协议。
func (s *Sim) Connect(aB BridgeID, aP PortID, bB BridgeID, bP PortID, cost int) (LinkID, error) {
	if cost <= 0 {
		return 0, errors.New("link cost must be positive")
	}
	ab, ok := s.bridges[aB]
	if !ok {
		return 0, fmt.Errorf("unknown bridge %d", aB)
	}
	bb, ok := s.bridges[bB]
	if !ok {
		return 0, fmt.Errorf("unknown bridge %d", bB)
	}
	if aB == bB && aP == bP {
		return 0, errors.New("cannot connect a port to itself")
	}
	if _, ok := ab.ports[aP]; ok {
		return 0, fmt.Errorf("port %d/%d already in use", aB, aP)
	}
	if _, ok := bb.ports[bP]; ok {
		return 0, fmt.Errorf("port %d/%d already in use", bB, bP)
	}
	id := LinkID(len(s.links))
	ab.ports[aP] = &portInfo{role: RoleDesignated, state: StateDiscarding, link: id}
	bb.ports[bP] = &portInfo{role: RoleDesignated, state: StateDiscarding, link: id}
	s.links[id] = &link{
		id: id, aBridge: aB, aPort: aP, bBridge: bB, bPort: bP, cost: cost, up: false,
	}
	return id, nil
}

// LinkUp 恢复（或首次启用）一条桥间链路，两端重新发起提议握手。
func (s *Sim) LinkUp(id LinkID) error {
	l, ok := s.links[id]
	if !ok {
		return fmt.Errorf("unknown link %d", id)
	}
	if l.edge {
		return fmt.Errorf("link %d is an edge link", id)
	}
	if l.up {
		return nil // 幂等
	}
	l.up = true
	pa := s.bridges[l.aBridge].ports[l.aPort]
	pb := s.bridges[l.bBridge].ports[l.bPort]
	pa.enabled, pb.enabled = true, true
	// 清除所有旧通告与握手记忆，通告代次 +1 使在途过期事件失效。
	pa.reset()
	pb.reset()
	s.recompute(l.aBridge)
	s.recompute(l.bBridge)
	return nil
}

// LinkDown 断开链路：两端立即停止转发并丢弃旧通告；在途消息到达时丢弃。
func (s *Sim) LinkDown(id LinkID) error {
	l, ok := s.links[id]
	if !ok {
		return fmt.Errorf("unknown link %d", id)
	}
	if l.edge || !l.up {
		return nil
	}
	l.up = false
	pa := s.bridges[l.aBridge].ports[l.aPort]
	pb := s.bridges[l.bBridge].ports[l.bPort]
	pa.enabled = false
	pb.enabled = false
	pa.reset()
	pb.reset()
	s.recompute(l.aBridge)
	s.recompute(l.bBridge)
	return nil
}

// SetCost 修改一条在用链路的累计端口代价，两端立即重新选路。
func (s *Sim) SetCost(id LinkID, cost int) error {
	if cost <= 0 {
		return errors.New("link cost must be positive")
	}
	l, ok := s.links[id]
	if !ok {
		return fmt.Errorf("unknown link %d", id)
	}
	if l.edge {
		return fmt.Errorf("edge link %d has no cost", id)
	}
	l.cost = cost
	if !l.up {
		return nil
	}
	s.recompute(l.aBridge)
	s.recompute(l.bBridge)
	return nil
}

// reset 清空端口的对端通告与握手状态，并推进通告代次。
func (p *portInfo) reset() {
	p.clearInfo()
	p.role = RoleDesignated
	p.state = StateDiscarding
	p.proposeRound = 0
	p.syncedRound = 0
}

// clearInfo 丢弃端口保存的对端通告并推进代次，使相关旧过期事件失效。
func (p *portInfo) clearInfo() {
	p.hasInfo = false
	p.info = Vector{}
	p.infoGen++
	p.infoRound = 0
	p.syncedRound = 0
}

// ---- 选路核心 ---------------------------------------------------------------

// rootVector 返回桥自身作为根时的初始向量（代价 0）。
func (s *Sim) rootVector(b BridgeID) Vector {
	return Vector{Root: b, Cost: 0, Sender: b}
}

// advertVector 计算指定端口当前应当向链路段通告的向量：
// 用本桥当前最优根向量，发送者改写为本桥/本端口。
func (s *Sim) advertVector(br *bridge, p PortID, best Vector) Vector {
	return Vector{Root: best.Root, Cost: best.Cost, Sender: br.id, Port: p}
}

// recompute 按最新保存的通告重新计算一个桥全部端口的角色与状态。
// 该函数是确定性的、无外部副作用（除了在需要时发出新提议）。
func (s *Sim) recompute(b BridgeID) {
	br := s.bridges[b]

	// 1) 选出根端口候选：本桥自身向量 vs 每个启用、持有通告的非边缘端口。
	best := s.rootVector(b)
	rp := PortID(-1)
	for pid, p := range br.ports {
		if p.edge || !p.enabled || !p.hasInfo {
			continue
		}
		cand := Vector{
			Root:   p.info.Root,
			Cost:   p.info.Cost + s.links[p.link].cost,
			Sender: p.info.Sender,
			Port:   p.info.Port,
		}
		if cand.Less(best) {
			best = cand
			rp = pid
		}
	}

	// 2) 逐端口确定角色与处理状态迁移（按端口编号确定遍历顺序）。
	portIDs := make([]PortID, 0, len(br.ports))
	for pid := range br.ports {
		portIDs = append(portIDs, pid)
	}
	sort.Slice(portIDs, func(i, j int) bool { return portIDs[i] < portIDs[j] })

	// 2a) 防环预处理：转发中的指定端口若在逐段比较中被对端压制
	//（对端通告严格更优，或同向量但本端桥/端口编号落败），必须在角色
	// 重算前先停止转发，避免新路径启用瞬间出现双向转发环。
	for _, pid := range portIDs {
		p := br.ports[pid]
		if p.edge || !p.enabled || !p.hasInfo || p.state != StateForwarding {
			continue
		}
		adv := s.advertVector(br, pid, best)
		loses := p.info.Less(adv) || (adv.equal(p.info) && tieLoses(adv, p.info))
		if loses && pid != rp {
			p.state = StateDiscarding
			p.proposeRound = 0
		}
	}

	for _, pid := range portIDs {
		p := br.ports[pid]
		if p.edge {
			// 边缘端口永远是指定转发端口，不参与任何握手。
			p.role = RoleDesignated
			p.state = StateForwarding
			continue
		}
		if !p.enabled {
			p.role = RoleDesignated
			p.state = StateDiscarding
			continue
		}

		adv := s.advertVector(br, pid, best)
		oldRole := p.role

		// 端口失去根端口角色（根路径失效、被更优路径替代）时，它此前保存的
		// 对端通告不再可信：清除后按逐段比较重新参与 DP/ALT 选举，避免用
		// 陈旧通告压制对端在故障切换后发出的新提议而形成死锁。
		if oldRole == RoleRoot && pid != rp && p.hasInfo {
			p.clearInfo()
		}

		if pid == rp {
			// --- 根端口：对端是该段的指定桥 ---
			p.role = RoleRoot
			if oldRole != RoleRoot {
				// 从 DP/ALT 切到 RP：旧下游必须先停止转发。
				p.state = StateDiscarding
			}
			if !p.hasInfo {
				p.state = StateDiscarding
				continue
			}
			// 对端通告对应轮号尚未同步过时执行 Sync（替代端口提升、
			// 新根端口建立都走同一条受控路径）。同步确认必须回带“对端
			// 通告自身的轮号”，对端指定端口只接受与自己在途提议同轮的确认。
			if p.syncedRound != p.infoRound {
				s.sync(br, pid)
				s.sendBPDU(b, pid, KindAgreement, adv, p.infoRound)
				p.syncedRound = p.infoRound
				p.state = StateForwarding
			} else {
				// 已经同步过该轮通告，保持/恢复转发。
				p.state = StateForwarding
			}
			continue
		}

		// --- 非根端口：用本端口通告向量与对端保存的通告逐段比较 ---
		if p.hasInfo {
			// 对端通告严格更优，或向量相同但本端在桥/端口编号决胜中落败：
			// 本端口为替代端口，保持丢弃。
			if p.info.Less(adv) || (adv.equal(p.info) && tieLoses(adv, p.info)) {
				p.role = RoleAlternate
				p.state = StateDiscarding
				p.proposeRound = 0
				continue
			}
			// 对端通告更差：本端口赢得该段，成为指定桥。
			// 若此前是替代端口（故障切换典型场景），必须主动发起新一轮
			// 提议，否则双方互相等待会造成转发死锁。
			if oldRole == RoleAlternate {
				p.role = RoleDesignated
				p.state = StateDiscarding
				p.proposeRound++
				p.proposedVector = adv
				s.sendBPDU(b, pid, KindProposal, adv, p.proposeRound)
				continue
			}
		}

		// --- 指定端口 ---
		p.role = RoleDesignated
		// 已经为当前向量发起过提议且轮号仍有效时，不重复提议：
		// 无论端口在等待确认（丢弃）还是已经转发，收到更差通告都不能
		// 推进轮号，否则正在路上的确认会被误判为陈旧确认。
		if p.proposeRound > 0 && adv.equal(p.proposedVector) {
			continue
		}
		// 启用新的桥间转发边（或向量变化重新启用）：
		// 先丢弃，发起新一轮 Proposal，等待对端带轮号的 Agreement。
		p.state = StateDiscarding
		p.proposeRound++
		p.proposedVector = adv
		s.sendBPDU(b, pid, KindProposal, adv, p.proposeRound)
	}
}

// sync 执行 RSTP 同步：把本桥除新根端口与边缘端口之外的指定端口全部
// 停止转发，保证新根端口转发后不存在回环的旧下游边。
func (s *Sim) sync(br *bridge, newRP PortID) {
	for pid, p := range br.ports {
		if pid == newRP || p.edge || !p.enabled {
			continue
		}
		if p.role == RoleDesignated {
			p.state = StateDiscarding
			// 旧握手结果作废，恢复转发需要重新提议。
			p.proposeRound = 0
		}
	}
}

// tieLoses 在两端根向量完全相同时判定本端是否输掉指定角色：
// 发送桥编号较大者输；桥相同则端口编号较大者输。
func tieLoses(adv, peer Vector) bool {
	if adv.Sender != peer.Sender {
		return adv.Sender > peer.Sender
	}
	return adv.Port > peer.Port
}

// ---- 消息发送与队列 ----------------------------------------------------------

func (s *Sim) sendBPDU(b BridgeID, p PortID, kind Kind, v Vector, round int) {
	pi := s.bridges[b].ports[p]
	l := s.links[pi.link]
	if l.edge || !l.up {
		return
	}
	s.step++
	msg := &BPDU{
		Kind: kind, Vector: v, Round: round,
		FromLink: l.id, FromBridge: b, FromPort: p,
	}
	s.queue = append(s.queue, &event{bpdu: msg, link: l.id, step: s.step})
}

// Tick 让所有当前指定端口主动重发一次普通 Hello 通告。
// 用于在没有外部拓扑变化时推进停滞的端口（测试可完全控制调用时机）。
func (s *Sim) Tick() {
	ids := make([]BridgeID, 0, len(s.bridges))
	for id := range s.bridges {
		ids = append(ids, id)
	}
	sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
	for _, id := range ids {
		br := s.bridges[id]
		pids := make([]PortID, 0, len(br.ports))
		for pid := range br.ports {
			pids = append(pids, pid)
		}
		sort.Slice(pids, func(i, j int) bool { return pids[i] < pids[j] })
		for _, pid := range pids {
			p := br.ports[pid]
			if p.edge || !p.enabled || p.role != RoleDesignated {
				continue
			}
			best := s.currentBest(br)
			adv := s.advertVector(br, pid, best)
			// Hello 是普通周期通告，不携带在途提议轮号（轮号固定为 0），
			// 因此不会触发新的同步握手，只用于刷新对端保存的通告。
			s.sendBPDU(id, pid, KindHello, adv, 0)
		}
	}
}

// currentBest 返回桥当前的最优根向量（含根端口累计代价）。
func (s *Sim) currentBest(br *bridge) Vector {
	best := s.rootVector(br.id)
	for _, p := range br.ports {
		if p.edge || !p.enabled || !p.hasInfo {
			continue
		}
		cand := Vector{
			Root:   p.info.Root,
			Cost:   p.info.Cost + s.links[p.link].cost,
			Sender: p.info.Sender,
			Port:   p.info.Port,
		}
		if cand.Less(best) {
			best = cand
		}
	}
	return best
}

// ScheduleExpire 在队列尾部安排一个端口通告过期事件，事件携带端口当前
// 通告代次。事件触发时只有代次仍匹配才生效，从而避免旧事件误清新通告。
func (s *Sim) ScheduleExpire(b BridgeID, p PortID) error {
	br, ok := s.bridges[b]
	if !ok {
		return fmt.Errorf("unknown bridge %d", b)
	}
	pi, ok := br.ports[p]
	if !ok {
		return fmt.Errorf("unknown port %d/%d", b, p)
	}
	return s.scheduleExpireGen(b, p, pi.infoGen)
}

// scheduleExpireGen 以指定代次安排过期事件，用于构造“在途旧过期事件”场景。
func (s *Sim) scheduleExpireGen(b BridgeID, p PortID, gen int) error {
	br, ok := s.bridges[b]
	if !ok {
		return fmt.Errorf("unknown bridge %d", b)
	}
	pi, ok := br.ports[p]
	if !ok {
		return fmt.Errorf("unknown port %d/%d", b, p)
	}
	s.step++
	s.queue = append(s.queue, &event{
		expire: true, link: pi.link, gen: gen, bridge: b, port: p, step: s.step,
	})
	return nil
}

// ---- 事件处理 ---------------------------------------------------------------

// Pending 返回队列中待处理事件的可读描述（副本，不修改队列）。
func (s *Sim) Pending() []string {
	out := make([]string, 0, len(s.queue))
	for _, e := range s.queue {
		out = append(out, e.String())
	}
	return out
}

// PendingLen 返回待处理事件数量。
func (s *Sim) PendingLen() int { return len(s.queue) }

// Step 处理队首事件并返回其可读描述；队列为空时返回错误。
func (s *Sim) Step() (string, error) {
	if len(s.queue) == 0 {
		return "", errors.New("queue is empty")
	}
	e := s.queue[0]
	s.queue = s.queue[1:]
	desc := e.String()
	if e.expire {
		s.handleExpire(e)
	} else {
		s.handleBPDU(e)
	}
	return desc, nil
}

// Drain 持续处理事件直到队列排空，返回处理的事件数量。
// 处理过程中新入队的事件也会被处理；无外部定时器，收敛后队列自然耗尽。
func (s *Sim) Drain() int {
	n := 0
	for len(s.queue) > 0 {
		if _, err := s.Step(); err != nil {
			break
		}
		n++
	}
	return n
}

func (s *Sim) handleExpire(e *event) {
	br := s.bridges[e.bridge]
	pi := br.ports[e.port]
	if !pi.enabled || !pi.hasInfo || pi.infoGen != e.gen {
		// 代次不匹配：这是陈旧过期事件，什么也不做。
		s.stats.Rejected++
		return
	}
	pi.hasInfo = false
	pi.info = Vector{}
	pi.infoGen++
	pi.infoRound = 0
	pi.syncedRound = 0
	pi.role = RoleDesignated
	pi.state = StateDiscarding
	s.stats.Expired++
	s.recompute(e.bridge)
}

func (s *Sim) handleBPDU(e *event) {
	m := e.bpdu
	l, ok := s.links[m.FromLink]
	if !ok || l.edge || !l.up {
		s.stats.Dropped++
		return
	}
	// 找到消息目的端口（链路另一端）。
	var dstB BridgeID
	var dstP PortID
	if l.aBridge == m.FromBridge && l.aPort == m.FromPort {
		dstB, dstP = l.bBridge, l.bPort
	} else if l.bBridge == m.FromBridge && l.bPort == m.FromPort {
		dstB, dstP = l.aBridge, l.aPort
	} else {
		s.stats.Dropped++
		return
	}
	pi := s.bridges[dstB].ports[dstP]
	if !pi.enabled {
		s.stats.Dropped++
		return
	}
	s.stats.Processed++

	if m.Kind == KindAgreement {
		// 确认的有效性由提议轮号保证：只有仍持有相同在途提议轮号的
		// 指定端口才能接受。提议方在确认途中换过路径（轮号已推进）或
		// 端口已不再是该段指定桥时，该确认即为陈旧/无关确认，拒绝计数。
		if pi.proposeRound == 0 || m.Round != pi.proposeRound {
			s.stats.StaleAck++
			return
		}
		if pi.role != RoleDesignated {
			// 端口已输掉指定角色（成为根/替代），确认不能使其转发。
			s.stats.StaleAck++
			return
		}
		pi.state = StateForwarding
		// 确认不改变端口保存的对端向量。
		return
	}

	// Proposal / Hello：刷新保存的通告，代次 +1 使此前安排的过期事件失效。
	pi.hasInfo = true
	pi.info = m.Vector
	pi.infoRound = m.Round
	pi.infoGen++
	s.recompute(dstB)
}

// ---- 结果查询 ---------------------------------------------------------------

// ForwardingEdge 是一条当前实际转发的边。
type ForwardingEdge struct {
	Link     LinkID
	Bridge   BridgeID
	Port     PortID
	Peer     BridgeID // 边缘边为 -1
	PeerPort PortID   // 边缘边为 -1
	Edge     bool
}

// ForwardingEdges 列出当前所有实际转发边（含边缘端口），按链路与桥编号排序。
func (s *Sim) ForwardingEdges() []ForwardingEdge {
	var out []ForwardingEdge
	ids := make([]LinkID, 0, len(s.links))
	for id := range s.links {
		ids = append(ids, id)
	}
	sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
	for _, id := range ids {
		l := s.links[id]
		if l.edge {
			pi := s.bridges[l.aBridge].ports[l.aPort]
			if pi.state == StateForwarding {
				out = append(out, ForwardingEdge{
					Link: id, Bridge: l.aBridge, Port: l.aPort,
					Peer: -1, PeerPort: -1, Edge: true,
				})
			}
			continue
		}
		if !l.up {
			continue
		}
		pa := s.bridges[l.aBridge].ports[l.aPort]
		pb := s.bridges[l.bBridge].ports[l.bPort]
		if pa.state == StateForwarding {
			out = append(out, ForwardingEdge{
				Link: id, Bridge: l.aBridge, Port: l.aPort,
				Peer: l.bBridge, PeerPort: l.bPort,
			})
		}
		if pb.state == StateForwarding {
			out = append(out, ForwardingEdge{
				Link: id, Bridge: l.bBridge, Port: l.bPort,
				Peer: l.aBridge, PeerPort: l.aPort,
			})
		}
	}
	return out
}

// HasCycle 仅在桥间转发边构成的无向图中检测回环；边缘边不参与。
func (s *Sim) HasCycle() bool {
	adj := make(map[BridgeID]map[BridgeID]bool)
	add := func(x, y BridgeID) {
		if adj[x] == nil {
			adj[x] = make(map[BridgeID]bool)
		}
		adj[x][y] = true
	}
	for _, l := range s.links {
		if l.edge || !l.up {
			continue
		}
		pa := s.bridges[l.aBridge].ports[l.aPort]
		pb := s.bridges[l.bBridge].ports[l.bPort]
		if pa.state == StateForwarding && pb.state == StateForwarding {
			add(l.aBridge, l.bBridge)
			add(l.bBridge, l.aBridge)
		}
	}
	seen := make(map[BridgeID]bool)
	// 对每个连通分量做 DFS，父节点之外遇到已访问节点即存在回环。
	for start := range adj {
		if seen[start] {
			continue
		}
		parent := map[BridgeID]BridgeID{start: -1}
		stack := []BridgeID{start}
		for len(stack) > 0 {
			cur := stack[len(stack)-1]
			stack = stack[:len(stack)-1]
			if seen[cur] {
				continue
			}
			seen[cur] = true
			for nb := range adj[cur] {
				if !seen[nb] {
					parent[nb] = cur
					stack = append(stack, nb)
				} else if parent[cur] != nb {
					return true
				}
			}
		}
	}
	return false
}

// RootOf 返回指定桥当前选出的根桥编号。
func (s *Sim) RootOf(b BridgeID) BridgeID {
	br := s.bridges[b]
	return s.currentBest(br).Root
}

// PortView 是端口状态的只读快照，供测试与展示使用。
type PortView struct {
	Bridge  BridgeID
	Port    PortID
	Role    Role
	State   State
	Edge    bool
	Link    LinkID
	Enabled bool
}

// Ports 返回全部端口快照，按桥编号、端口编号排序。
func (s *Sim) Ports() []PortView {
	var out []PortView
	bids := make([]BridgeID, 0, len(s.bridges))
	for id := range s.bridges {
		bids = append(bids, id)
	}
	sort.Slice(bids, func(i, j int) bool { return bids[i] < bids[j] })
	for _, b := range bids {
		br := s.bridges[b]
		pids := make([]PortID, 0, len(br.ports))
		for pid := range br.ports {
			pids = append(pids, pid)
		}
		sort.Slice(pids, func(i, j int) bool { return pids[i] < pids[j] })
		for _, pid := range pids {
			p := br.ports[pid]
			out = append(out, PortView{
				Bridge: b, Port: pid, Role: p.role, State: p.state,
				Edge: p.edge, Link: p.link, Enabled: p.enabled,
			})
		}
	}
	return out
}

// Stats 返回处理计数快照。
func (s *Sim) Stats() Stats { return s.stats }

// Snapshot 以多行文本输出当前角色/状态，便于调试与逐步观察。
func (s *Sim) Snapshot() string {
	out := ""
	for _, v := range s.Ports() {
		state := v.State.String()
		if !v.Enabled && !v.Edge {
			state = "DOWN"
		}
		out += fmt.Sprintf("bridge=%d port=%d role=%s state=%s edge=%v link=%d\n",
			v.Bridge, v.Port, v.Role, state, v.Edge, v.Link)
	}
	return out
}
