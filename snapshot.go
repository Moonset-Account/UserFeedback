package ringsim

import (
	"bytes"
	"encoding/gob"
)

func init() {
	// 让 gob 能编码 Packet 接口背后的具体报文类型。
	gob.Register(&tokenPacket{})
	gob.Register(&electionPacket{})
	// 输出轨迹中的具体记录类型。
	gob.Register(LegalSend{})
	gob.Register(TokenHandover{})
	gob.Register(GenerationOpened{})
	gob.Register(ElectionFailed{})
	gob.Register(StalePacketRejected{})
	gob.Register(Violation{})
}

// 以下 *Snap 结构是快照的序列化表示，字段全部导出以供 gob 使用。

type nodeSnap struct {
	ID            NodeID
	Alive         bool
	CurrentGen    Generation
	HeldToken     *tokenPacket
	Pending       int
	NextReqSeq    int
	SeenTokens    []TokenID
	VotedElection []ElectionID
}

type linkSnap struct {
	Key     string
	Low     NodeID
	High    NodeID
	Up      bool
	QueueAB []Packet // low -> high
	QueueBA []Packet // high -> low
}

type genSnap struct {
	Gen         Generation
	Coordinator NodeID
	Voters      []NodeID
	LeaseEnd    int64
}

// Snapshot 是模拟器在某一事件边界的可序列化完整状态，可用于中途续跑。
type Snapshot struct {
	N           int
	Clock       int64
	NextTok     int
	NextElec    int
	LeaseLength int64
	EventCount  int
	Nodes       []nodeSnap
	Links       []linkSnap
	Gens        []genSnap
	Trace       []Output
}

// SaveSnapshot 捕获当前模拟器状态（含输出轨迹与在途队列）。
func (s *Simulator) SaveSnapshot() *Snapshot {
	snap := &Snapshot{
		N:           s.n,
		Clock:       s.clock,
		NextTok:     s.nextTok,
		NextElec:    s.nextElec,
		LeaseLength: s.leaseLength,
		EventCount:  s.EventCount,
		Trace:       append([]Output(nil), s.trace...),
	}
	for i := 0; i < s.n; i++ {
		id := NodeID(i)
		nd := s.nodes[id]
		ns := nodeSnap{
			ID:         id,
			Alive:      nd.Alive,
			CurrentGen: nd.CurrentGen,
			HeldToken:  nd.HeldToken,
			Pending:    nd.Pending,
			NextReqSeq: nd.NextReqSeq,
		}
		for tid := range nd.SeenTokens {
			ns.SeenTokens = append(ns.SeenTokens, tid)
		}
		for eid := range nd.VotedElection {
			ns.VotedElection = append(ns.VotedElection, eid)
		}
		snap.Nodes = append(snap.Nodes, ns)
	}
	for key, ls := range s.links {
		snap.Links = append(snap.Links, linkSnap{
			Key:     key,
			Low:     ls.Low,
			High:    ls.High,
			Up:      ls.Up,
			QueueAB: append([]Packet(nil), ls.QueueAB...),
			QueueBA: append([]Packet(nil), ls.QueueBA...),
		})
	}
	for _, rec := range s.gens {
		snap.Gens = append(snap.Gens, genSnap{
			Gen:         rec.Gen,
			Coordinator: rec.Coordinator,
			Voters:      append([]NodeID(nil), rec.Voters...),
			LeaseEnd:    rec.LeaseEnd,
		})
	}
	return snap
}

// Restore 从快照构造一个等价的新模拟器（快照本身不被修改）。
func (snap *Snapshot) Restore() *Simulator {
	s := &Simulator{
		n:           snap.N,
		nodes:       map[NodeID]*nodeState{},
		links:       map[string]*linkState{},
		gens:        map[Generation]*genRecord{},
		clock:       snap.Clock,
		nextTok:     snap.NextTok,
		nextElec:    snap.NextElec,
		leaseLength: snap.LeaseLength,
		EventCount:  snap.EventCount,
		trace:       append([]Output(nil), snap.Trace...),
	}
	for _, ns := range snap.Nodes {
		nd := &nodeState{
			Alive:         ns.Alive,
			CurrentGen:    ns.CurrentGen,
			HeldToken:     ns.HeldToken,
			Pending:       ns.Pending,
			NextReqSeq:    ns.NextReqSeq,
			SeenTokens:    map[TokenID]bool{},
			VotedElection: map[ElectionID]bool{},
		}
		for _, tid := range ns.SeenTokens {
			nd.SeenTokens[tid] = true
		}
		for _, eid := range ns.VotedElection {
			nd.VotedElection[eid] = true
		}
		s.nodes[ns.ID] = nd
	}
	for _, ls := range snap.Links {
		s.links[ls.Key] = &linkState{
			Low:     ls.Low,
			High:    ls.High,
			Up:      ls.Up,
			QueueAB: append([]Packet(nil), ls.QueueAB...),
			QueueBA: append([]Packet(nil), ls.QueueBA...),
		}
	}
	for _, gs := range snap.Gens {
		s.gens[gs.Gen] = &genRecord{
			Gen:         gs.Gen,
			Coordinator: gs.Coordinator,
			Voters:      append([]NodeID(nil), gs.Voters...),
			LeaseEnd:    gs.LeaseEnd,
		}
	}
	return s
}

// Encode 用 gob 把快照序列化为字节（离线本地使用，不访问外部系统）。
func (snap *Snapshot) Encode() ([]byte, error) {
	var buf bytes.Buffer
	if err := gob.NewEncoder(&buf).Encode(snap); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

// DecodeSnapshot 从 gob 字节恢复快照。
func DecodeSnapshot(data []byte) (*Snapshot, error) {
	snap := &Snapshot{}
	if err := gob.NewDecoder(bytes.NewReader(data)).Decode(snap); err != nil {
		return nil, err
	}
	return snap, nil
}

// clone 深拷贝模拟器，供交错枚举反复回溯（不走 gob，避免重复注册开销）。
func (s *Simulator) clone() *Simulator {
	return s.SaveSnapshot().Restore()
}
