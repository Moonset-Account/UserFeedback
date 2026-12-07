// Package ringsim 实现一个事件驱动的令牌环（token ring）协议模拟器。
//
// 协议要点（题面规则的形式化）：
//   - 节点只能持有“当前代”的令牌才能发送；发送完毕后把令牌交给环上后继。
//   - 链路断开会使成员表沿环分裂；租期（lease）结束后，只有拿到原成员严格多数
//     （2*votes > N）确认的一侧才能开启新一代并铸造新令牌。
//   - 合环/修复后，旧代缓存的令牌与迟到的选举确认会回流，协议必须按代次拒绝。
//   - 模拟器不阻止“双持权 / 无请求却发送”等异常，而是检测并输出 Violation，
//     供交错枚举定位最短前缀。
package ringsim

// NodeID 是环上节点的固定编号，后继为 (id+1) mod N。
type NodeID int

// Generation 是令牌代次，初始代为 1，每次成功选举 +1。
type Generation int

// TokenID 唯一标识一次铸造的令牌：同一代内 Seq 单调递增。
type TokenID struct {
	Gen Generation
	Seq int
}

// ElectionID 唯一标识一次选举尝试。
type ElectionID struct {
	Gen Generation // 试图开启的新一代代次
	Seq int        // 模拟器内单调递增
}

// ---- 网络报文（在链路方向队列中传输，支持快照序列化） ----

// Packet 是环上传播的报文。
type Packet interface {
	packetType() string
	src() NodeID
}

// tokenPacket 携带某一代的令牌。
type tokenPacket struct {
	Gen      Generation
	ID       TokenID
	LeaseEnd int64
	From     NodeID
}

func (p *tokenPacket) packetType() string { return "token" }
func (p *tokenPacket) src() NodeID        { return p.From }

// electionPacket 是选举投票报文，沿环收集组件内成员投票，
// 到达断链/宕机边界时由控制面直接送回协调者。
type electionPacket struct {
	ElectionID  ElectionID
	Gen         Generation // 候选新一代
	Coordinator NodeID
	Members     []NodeID // 发起选举时该组件的完整成员表
	Voters      []NodeID // 已投票成员
	From        NodeID
	LeaseEnd    int64
}

func (p *electionPacket) packetType() string { return "election" }
func (p *electionPacket) src() NodeID        { return p.From }

// ---- 输入事件 ----

// Event 是模拟器的输入事件。处理是确定性的：同样的事件序列得到同样的输出轨迹。
type Event interface {
	apply(*Simulator)
}

// RequestEvent：节点产生一个发送请求。若节点正持权则立即发送，否则排队等待令牌。
type RequestEvent struct {
	Node NodeID
}

func (e RequestEvent) apply(s *Simulator) { s.onRequest(e.Node) }

// TickEvent：把全局逻辑时钟推进到 Clock（只接受单调不减的值），并处理租期到期选举。
type TickEvent struct {
	Clock int64
}

func (e TickEvent) apply(s *Simulator) { s.onTick(e.Clock) }

// LinkFaultEvent：断开两个相邻节点间的双向链路（队列保留，以模拟缓存报文回流）。
type LinkFaultEvent struct {
	A, B NodeID
}

func (e LinkFaultEvent) apply(s *Simulator) { s.onLinkFault(e.A, e.B) }

// LinkRepairEvent：修复双向链路；若端点正持权且后继恰在对端，则立即转交。
type LinkRepairEvent struct {
	A, B NodeID
}

func (e LinkRepairEvent) apply(s *Simulator) { s.onLinkRepair(e.A, e.B) }

// NodeFaultEvent：节点宕机，丢失内存中的令牌并清空相邻链路队列；稳定存储（代次等）保留。
type NodeFaultEvent struct {
	Node NodeID
}

func (e NodeFaultEvent) apply(s *Simulator) { s.onNodeFault(e.Node) }

// NodeRestartEvent：节点重启，代次信息保留但不持有任何令牌。
type NodeRestartEvent struct {
	Node NodeID
}

func (e NodeRestartEvent) apply(s *Simulator) { s.onNodeRestart(e.Node) }

// DeliverEvent：投递指定方向链路队列队首的报文（模拟“收包”事件）。
type DeliverEvent struct {
	From, To NodeID
}

func (e DeliverEvent) apply(s *Simulator) { s.onDeliver(e.From, e.To) }

// RecvEvent：让节点直接收到一个报文（测试/快照续跑时注入回流报文用）。
type RecvEvent struct {
	Node   NodeID
	Packet Packet
}

func (e RecvEvent) apply(s *Simulator) {
	if e.Packet != nil {
		s.dispatch(e.Node, e.Packet)
	}
}

// PumpEvent：按确定性顺序自动投递最多 Steps 个队列报文，0 表示用默认上限。
type PumpEvent struct {
	Steps int
}

func (e PumpEvent) apply(s *Simulator) {
	steps := e.Steps
	if steps <= 0 {
		steps = 1000
	}
	for i := 0; i < steps; i++ {
		key, ok := s.firstNonEmptyQueue()
		if !ok {
			return
		}
		// firstNonEmptyQueue 只返回 Up 链路，这里直接投递队首。
		ls := s.link(key.A, key.B)
		q := ls.dirQueue(key.A, key.B)
		p := (*q)[0]
		*q = (*q)[1:]
		s.dispatch(key.B, p)
	}
}

// ---- 输出记录 ----

// Output 是模拟器输出轨迹中的一条记录。
type Output interface {
	Kind() string
	At() int64
}

// LegalSend：一次合法发送，Basis 给出持权依据。
type LegalSend struct {
	Clock      int64
	Node       NodeID
	Gen        Generation
	TokenID    TokenID
	RequestSeq int
	LeaseEnd   int64
	Basis      string
}

func (o LegalSend) Kind() string { return "legal-send" }
func (o LegalSend) At() int64    { return o.Clock }

// TokenHandover：令牌被交给环上后继（入队时刻记录）。
type TokenHandover struct {
	Clock   int64
	From    NodeID
	To      NodeID
	Gen     Generation
	TokenID TokenID
}

func (o TokenHandover) Kind() string { return "token-handover" }
func (o TokenHandover) At() int64    { return o.Clock }

// GenerationOpened：一侧凭严格多数确认开启新一代。
type GenerationOpened struct {
	Clock        int64
	Gen          Generation
	Coordinator  NodeID
	Voters       []NodeID
	MemberCount  int // 该侧组件成员数
	TotalMembers int // 环的原始成员数 N
	LeaseEnd     int64
	Basis        string
}

func (o GenerationOpened) Kind() string { return "generation-opened" }
func (o GenerationOpened) At() int64    { return o.Clock }

// ElectionFailed：一次选举尝试失败（未达严格多数、投票不完整或租期未到）。
type ElectionFailed struct {
	Clock        int64
	Gen          Generation
	Coordinator  NodeID
	VoterCount   int
	MemberCount  int
	TotalMembers int
	Reason       string
}

func (o ElectionFailed) Kind() string { return "election-failed" }
func (o ElectionFailed) At() int64    { return o.Clock }

// StalePacketRejected：旧代缓存令牌或迟到/重复确认被拒绝。
type StalePacketRejected struct {
	Clock     int64
	Node      NodeID
	Packet    string
	PacketGen Generation
	NodeGen   Generation
	Reason    string
}

func (o StalePacketRejected) Kind() string { return "stale-packet-rejected" }
func (o StalePacketRejected) At() int64    { return o.Clock }

// Violation：检测到安全违例。Type 取值 dual-hold 或 spurious-send。
type Violation struct {
	Clock      int64
	Type       string
	Detail     string
	Nodes      []NodeID
	EventIndex int // 违例首次出现时轨迹中已处理的事件数（1 基）
}

func (o Violation) Kind() string { return "violation:" + o.Type }
func (o Violation) At() int64    { return o.Clock }
