package ringsim

// NewTokenPacket 构造一个令牌报文，供 RecvEvent 注入（例如模拟合环后回流的
// 旧代缓存令牌）。正常协议路径中的令牌由模拟器内部铸造与转交。
func NewTokenPacket(gen Generation, seq int, leaseEnd int64, from NodeID) Packet {
	return &tokenPacket{
		Gen:      gen,
		ID:       TokenID{Gen: gen, Seq: seq},
		LeaseEnd: leaseEnd,
		From:     from,
	}
}

// PacketGeneration 返回报文携带的代次（令牌或选举报文），便于测试断言。
func PacketGeneration(p Packet) Generation {
	switch q := p.(type) {
	case *tokenPacket:
		return q.Gen
	case *electionPacket:
		return q.Gen
	default:
		return 0
	}
}

// HeldTokenGeneration 返回节点当前持有令牌的代次；未持权返回 0 与 false。
func (s *Simulator) HeldTokenGeneration(id NodeID) (Generation, bool) {
	nd, ok := s.nodes[id]
	if !ok || !nd.Alive || nd.HeldToken == nil {
		return 0, false
	}
	return nd.HeldToken.Gen, true
}

// CurrentGeneration 返回节点已采纳的最新代次。
func (s *Simulator) CurrentGeneration(id NodeID) Generation {
	if nd, ok := s.nodes[id]; ok {
		return nd.CurrentGen
	}
	return 0
}

// PendingRequests 返回节点排队等待发送的请求数。
func (s *Simulator) PendingRequests(id NodeID) int {
	if nd, ok := s.nodes[id]; ok {
		return nd.Pending
	}
	return 0
}

// IsAlive 返回节点当前是否存活。
func (s *Simulator) IsAlive(id NodeID) bool {
	if nd, ok := s.nodes[id]; ok {
		return nd.Alive
	}
	return false
}

// IsLinkUp 返回相邻链路当前是否连通。
func (s *Simulator) IsLinkUp(a, b NodeID) bool {
	if ls := s.link(a, b); ls != nil {
		return ls.Up
	}
	return false
}

// QueueDepth 返回 from->to 方向链路上缓存的报文数；非相邻节点返回 -1。
func (s *Simulator) QueueDepth(from, to NodeID) int {
	ls := s.link(from, to)
	if ls == nil {
		return -1
	}
	q := ls.dirQueue(from, to)
	if q == nil {
		return -1
	}
	return len(*q)
}
