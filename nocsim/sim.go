// Package nocsim implements a cycle-accurate, virtual-channel (VC) based
// on-chip network switch/interconnect simulator.
//
// Timing conventions (all arbitration uses the state at the beginning of a
// cycle; state changes are committed at the cycle boundary):
//
//  1. Buffered credits are returned to the upstream sender two cycles after
//     the downstream input port consumes (pops) a flit: a pop in cycle t
//     schedules a credit event that becomes usable at the beginning of
//     cycle t+2. One cycle is link traversal of the credit, matching the
//     "returned one beat after the downstream takes the flit" wording.
//  2. A head flit first reserves (allocates) the next-hop input VC. The
//     reservation is released only when the tail flit leaves that VC.
//  3. Round-robin arbitration pointers advance only for the requester that
//     wins; losing contenders leave the pointer untouched.
//  4. Injection of a flit whose InjectAt is t happens at the end of cycle t,
//     so it becomes arbitrable from cycle t+1 onward.
package nocsim

import (
	"errors"
	"fmt"
)

// FlitType identifies head / body / tail flits.
type FlitType int

const (
	// Head is the first flit of a packet and performs VC allocation.
	Head FlitType = iota
	// Body is any middle flit of a packet.
	Body
	// Tail is the last flit of a packet and releases the reserved VC.
	Tail
)

// String renders a flit type as H/B/T.
func (f FlitType) String() string {
	switch f {
	case Head:
		return "H"
	case Body:
		return "B"
	case Tail:
		return "T"
	default:
		return "?"
	}
}

// RouterCfg describes one switch: Ports external bidirectional ports plus one
// local injection/ejection port. Every input port has VCs virtual channels,
// each with BufCap buffer slots.
type RouterCfg struct {
	Name   string
	Ports  int
	VCs    int
	BufCap int
}

// LinkCfg is a directed link from (FromRouter, FromPort) to the input port
// (ToRouter, ToPort).
type LinkCfg struct {
	FromRouter int
	FromPort   int
	ToRouter   int
	ToPort     int
}

// Topology bundles router and link configuration.
type Topology struct {
	Routers []RouterCfg
	Links   []LinkCfg
}

// Hop is one fixed-route decision: at Router, leave through OutputPort.
// The last hop uses LocalOut and denotes ejection.
type Hop struct {
	Router     int
	OutputPort int
}

// PacketCfg is one input packet.
type PacketCfg struct {
	// ID must be unique and non-negative.
	ID int
	// Source is the router whose local terminal injects the packet.
	Source int
	// InjectAt is the cycle at which the head flit is offered for injection.
	InjectAt int
	// Flits is the explicit H/B/T sequence; Flits[0] must be Head and the
	// last element must be Tail. A one-flit packet may be Head alone, in
	// which case that flit is both head and tail.
	Flits []FlitType
	// Route is the per-hop fixed route, ending with a LocalOut ejection hop.
	Route []Hop
}

// Config is the full simulator input.
type Config struct {
	Topo    Topology
	Packets []PacketCfg
	// RRStart gives the initial round-robin pointer (input port index) for
	// each output port of each router: RRStart[router][outputPort]. Missing
	// entries default to 0.
	RRStart map[int]map[int]int
	// MaxCycles bounds the run; 0 selects a built-in default.
	MaxCycles int
}

// LocalOut / LocalIn name the local terminal port index.
const LocalOut = -1

// localPortIndex returns the array index used for the local port, which is
// always the last input/output port slot.
func localPortIndex(r RouterCfg) int { return r.Ports }

// HopCross records one flit crossing one switch output.
type HopCross struct {
	Cycle  int
	Router int
	// InputPort is the internal input-port array index the flit left from;
	// the local terminal port is always the last index (== router Ports).
	InputPort int
	// OutputPort uses external numbering: a normal port index, or LocalOut
	// (-1) for an ejection.
	OutputPort int
	// DownstreamVC is the input VC reserved at the next router; -1 on ejection.
	DownstreamVC int
}

// PacketResult is the per-packet trace and terminal state.
type PacketResult struct {
	PacketID       int
	Delivered      bool
	DeliveredCycle int // -1 while in flight
	InjectedFlits  int
	// HopTrace[f] is the ordered list of crossings of flit f.
	HopTrace [][]HopCross
	// AssignedVC[j] is the downstream input VC reserved when the head flit
	// executes route hop j; -1 for the ejection hop / before allocation.
	AssignedVC []int
}

// VCState is the final (or stall-time) state of one input VC.
type VCState struct {
	Occupancy int
	// Holder is the packet id currently reserving this VC, or -1.
	Holder int
	// HeadPacket is the packet id of the flit at the buffer head, or -1.
	HeadPacket int
	// HeadFlit is the flit index inside HeadPacket.
	HeadFlit int
}

// PortState is the state of one input port.
type PortState struct {
	VCs []VCState
}

// RouterState is the exported state of one router.
type RouterState struct {
	Router int
	Inputs []PortState
	// RRPointer[o] is the current round-robin pointer of output port o.
	RRPointer []int
}

// WaitEdge is one "packet waits for packet" relation observed during a stall.
type WaitEdge struct {
	From   int
	To     int
	Reason string
	// PendingCredit is true when an in-flight credit targets the resource
	// this edge waits on; such a credit becomes usable on the next cycle.
	PendingCredit bool
	Resource      string
}

// StallKind classifies a zero-progress observation.
type StallKind int

const (
	// StallCyclic is a circular hold-and-wait (deadlock).
	StallCyclic StallKind = iota
	// StallCreditPending is an acyclic (or breakable) wait that resumes once
	// in-flight buffer credits are returned.
	StallCreditPending
	// StallNoCycleNoCredit is a defensive fallback that should not occur in
	// a correctly configured run.
	StallNoCycleNoCredit
)

// StallSnapshot is a diagnosis of a zero-progress cycle.
type StallSnapshot struct {
	Cycle          int
	Kind           StallKind
	CycleChain     []int // packet ids forming a wait-for cycle, empty if none
	Edges          []WaitEdge
	PendingCredits int
	// ResumedAt is the first later cycle with progress; 0 if the run halted.
	ResumedAt int
}

// Result is the full simulator output.
type Result struct {
	// CyclesRan is the number of simulated cycles (cycles are 0-based; a run
	// that halts in cycle t ran t+1 cycles).
	CyclesRan  int
	Halted     bool
	HaltReason string
	Packets    []PacketResult
	Routers    []RouterState
	// Stalls lists every observed zero-progress cycle diagnosis. A transient
	// stall carries a non-zero ResumedAt; the final deadlock snapshot has
	// ResumedAt == 0.
	Stalls []StallSnapshot
}

type creditTarget struct {
	router int
	port   int
	vc     int
}

type creditEvent struct {
	at     int
	target creditTarget
}

type bufEntry struct {
	packet  int
	flitIdx int
	flit    FlitType
	// enteredAt is the cycle at the end of which the flit entered this VC.
	// It becomes arbitrable from enteredAt+1.
	enteredAt int
}

type vcRuntime struct {
	buf []bufEntry
	// holder is the packet id reserving this VC, or -1 when free.
	holder   int
	assigned bool
	// nextVC is the downstream input VC reserved at the next route hop by
	// the head flit currently flowing through this VC. Body/tail flits reuse
	// it; -1 means "not allocated yet".
	nextVC int
}

type inputRuntime struct {
	vcs []vcRuntime
}

type routerRuntime struct {
	cfg     RouterCfg
	inputs  []inputRuntime // length Ports+1, local port last
	rr      []int          // global output arbiter pointer, length Ports+1
	localRR []int          // per-input-port local VC arbiter pointer
}

type packetRuntime struct {
	cfg        PacketCfg
	injected   int
	delivered  bool
	delivCycle int
	hopTrace   [][]HopCross
	assignedVC []int
	localVC    int // VC used at the source local input port; -1 before inject
}

type linkTarget struct {
	router int
	port   int
}

// Simulator holds all runtime state.
type Simulator struct {
	cfg     Config
	routers []routerRuntime
	packets []packetRuntime
	// credits keys a pool by its *downstream destination VC*: the value is
	// the number of free slots currently known to the upstream sender. A
	// pop schedules an increment of the same key two cycles later.
	credits map[creditTarget]int
	events  []creditEvent
	// fwd[r][o] is the destination input port of the link leaving router r
	// through output port o.
	fwd map[int]map[int]linkTarget
	// termQueue[r] = packet ids waiting at terminal r in FIFO order.
	termQueue map[int][]int
	// tick is the cycle currently being simulated.
	tick       int
	idleRun    int
	stalls     []StallSnapshot
	cycles     int
	halted     bool
	haltReason string
}

// New validates the configuration and constructs a Simulator.
func New(cfg Config) (*Simulator, error) {
	if err := validate(cfg); err != nil {
		return nil, err
	}
	s := &Simulator{
		cfg:       cfg,
		credits:   make(map[creditTarget]int),
		fwd:       make(map[int]map[int]linkTarget),
		termQueue: make(map[int][]int),
	}
	for r, rc := range cfg.Topo.Routers {
		rr := make([]int, rc.Ports+1)
		if m, ok := cfg.RRStart[r]; ok {
			for o, v := range m {
				// RRStart keys/values use external port numbering; the local
				// terminal port is addressed with LocalOut and stored last.
				idx := o
				if o == LocalOut {
					idx = localPortIndex(rc)
				}
				val := v
				if val == LocalOut {
					val = localPortIndex(rc)
				}
				if idx >= 0 && idx < len(rr) {
					rr[idx] = mod(val, rc.Ports+1)
				}
			}
		}
		rt := routerRuntime{cfg: rc, rr: rr}
		for p := 0; p <= rc.Ports; p++ {
			pr := inputRuntime{vcs: make([]vcRuntime, rc.VCs)}
			for v := range pr.vcs {
				pr.vcs[v].holder = -1
				pr.vcs[v].nextVC = -1
			}
			rt.inputs = append(rt.inputs, pr)
			rt.localRR = append(rt.localRR, 0)
		}
		s.routers = append(s.routers, rt)
	}
	// Link tables and initial buffer credits. Every input VC starts with a
	// full credit balance (held by its upstream sender).
	for _, l := range cfg.Topo.Links {
		if s.fwd[l.FromRouter] == nil {
			s.fwd[l.FromRouter] = make(map[int]linkTarget)
		}
		s.fwd[l.FromRouter][l.FromPort] = linkTarget{router: l.ToRouter, port: l.ToPort}
		cap := cfg.Topo.Routers[l.ToRouter].BufCap
		for v := 0; v < cfg.Topo.Routers[l.ToRouter].VCs; v++ {
			s.credits[creditTarget{router: l.ToRouter, port: l.ToPort, vc: v}] = cap
		}
	}
	// Local input ports are fed by the router's own terminal.
	for r, rc := range cfg.Topo.Routers {
		lp := localPortIndex(rc)
		for v := 0; v < rc.VCs; v++ {
			s.credits[creditTarget{router: r, port: lp, vc: v}] = rc.BufCap
		}
	}
	// Packet runtime state.
	seenID := make(map[int]bool)
	for _, pc := range cfg.Packets {
		if seenID[pc.ID] {
			return nil, fmt.Errorf("duplicate packet id %d", pc.ID)
		}
		seenID[pc.ID] = true
		tr := make([][]HopCross, len(pc.Flits))
		av := make([]int, len(pc.Route))
		for j := range av {
			av[j] = -1
		}
		s.packets = append(s.packets, packetRuntime{
			cfg:        pc,
			delivCycle: -1,
			hopTrace:   tr,
			assignedVC: av,
			localVC:    -1,
		})
	}
	return s, nil
}

func validate(cfg Config) error {
	if len(cfg.Topo.Routers) == 0 {
		return errors.New("topology has no routers")
	}
	for r, rc := range cfg.Topo.Routers {
		if rc.Ports < 0 || rc.VCs <= 0 || rc.BufCap <= 0 {
			return fmt.Errorf("router %d: invalid ports/vcs/bufcap", r)
		}
	}
	linkSeen := make(map[[2]int]bool)
	inSeen := make(map[[2]int]bool)
	for _, l := range cfg.Topo.Links {
		if l.FromRouter < 0 || l.FromRouter >= len(cfg.Topo.Routers) ||
			l.ToRouter < 0 || l.ToRouter >= len(cfg.Topo.Routers) {
			return fmt.Errorf("link references unknown router: %+v", l)
		}
		if l.FromPort < 0 || l.FromPort >= cfg.Topo.Routers[l.FromRouter].Ports ||
			l.ToPort < 0 || l.ToPort >= cfg.Topo.Routers[l.ToRouter].Ports {
			return fmt.Errorf("link references invalid port: %+v", l)
		}
		out := [2]int{l.FromRouter, l.FromPort}
		in := [2]int{l.ToRouter, l.ToPort}
		if linkSeen[out] {
			return fmt.Errorf("duplicate link output %v", out)
		}
		if inSeen[in] {
			return fmt.Errorf("two links land on input %v", in)
		}
		linkSeen[out] = true
		inSeen[in] = true
	}
	for _, pc := range cfg.Packets {
		if pc.ID < 0 {
			return fmt.Errorf("packet id must be non-negative: %d", pc.ID)
		}
		if len(pc.Flits) == 0 {
			return fmt.Errorf("packet %d has no flits", pc.ID)
		}
		if pc.Flits[0] != Head {
			return fmt.Errorf("packet %d must start with a Head flit", pc.ID)
		}
		// The last flit must be Tail, except that a one-flit packet is a
		// combined head/tail and may be written as Head alone.
		if len(pc.Flits) > 1 && pc.Flits[len(pc.Flits)-1] != Tail {
			return fmt.Errorf("packet %d must end with a Tail flit", pc.ID)
		}
		for i, f := range pc.Flits {
			if f != Head && f != Body && f != Tail {
				return fmt.Errorf("packet %d flit %d has invalid type", pc.ID, i)
			}
		}
		if len(pc.Route) == 0 || pc.Source < 0 || pc.Source >= len(cfg.Topo.Routers) {
			return fmt.Errorf("packet %d has invalid source/route", pc.ID)
		}
		if pc.Route[0].Router != pc.Source {
			return fmt.Errorf("packet %d route must start at its source router", pc.ID)
		}
		last := pc.Route[len(pc.Route)-1]
		if last.OutputPort != LocalOut {
			return fmt.Errorf("packet %d route must end with a LocalOut ejection hop", pc.ID)
		}
		for j, h := range pc.Route {
			if h.Router < 0 || h.Router >= len(cfg.Topo.Routers) {
				return fmt.Errorf("packet %d hop %d references unknown router", pc.ID, j)
			}
			if h.OutputPort == LocalOut {
				if j != len(pc.Route)-1 {
					return fmt.Errorf("packet %d ejects before route end", pc.ID)
				}
				continue
			}
			rc := cfg.Topo.Routers[h.Router]
			if h.OutputPort < 0 || h.OutputPort >= rc.Ports {
				return fmt.Errorf("packet %d hop %d invalid output port", pc.ID, j)
			}
		}
		if pc.InjectAt < 0 {
			return fmt.Errorf("packet %d negative injection time", pc.ID)
		}
	}
	return nil
}

func mod(a, m int) int {
	r := a % m
	if r < 0 {
		r += m
	}
	return r
}

// isTail reports whether flit f of packet pid is the packet's last flit. A
// one-flit packet (just Head) is therefore both head and tail.
func (s *Simulator) isTail(pid, f int) bool {
	return f == len(s.packets[pid].cfg.Flits)-1
}

// Run simulates until every packet is delivered, a deadlock halts the run, or
// MaxCycles is reached.
func Run(cfg Config) (*Result, error) {
	s, err := New(cfg)
	if err != nil {
		return nil, err
	}
	max := cfg.MaxCycles
	if max <= 0 {
		max = 10000
	}
	for t := 0; t < max; t++ {
		s.cycles = t + 1
		progress := s.step(t)
		if s.allDone() {
			return s.export(), nil
		}
		// A zero-progress cycle is only a network stall when at least one
		// flit present at the cycle start could not move. Flits injected at
		// the end of this very cycle have not yet had an arbitration chance.
		if !progress && s.workInNetwork() && s.hasArbitrableFlit(t) {
			// Zero-progress cycle with work still in the network.
			s.idleRun++
			snap := s.diagnose(t)
			s.stalls = append(s.stalls, snap)
			if s.idleRun < 2 {
				continue // give in-flight credits one more cycle to land
			}
			// Second consecutive idle cycle: nothing in flight unblocked the
			// network, so a cyclic hold-and-wait is a genuine deadlock.
			s.halted = true
			switch snap.Kind {
			case StallCyclic:
				s.haltReason = "deadlock: cyclic wait-for chain"
			case StallCreditPending:
				s.haltReason = "deadlock: cyclic wait-for chain (credits still in flight)"
			default:
				s.haltReason = "stalled: no resolvable wait relation"
			}
			return s.export(), nil
		}
		if progress {
			if s.idleRun > 0 {
				// The previous idle cycle was transient; record when flow resumed.
				s.stalls[len(s.stalls)-1].ResumedAt = t
			}
			s.idleRun = 0
		}
	}
	s.halted = true
	s.haltReason = "max cycles exhausted"
	return s.export(), nil
}

// step executes one cycle and reports whether any flit moved.
func (s *Simulator) step(t int) bool {
	s.tick = t
	// 1. Credits whose two-cycle return delay has elapsed become usable.
	kept := s.events[:0]
	for _, ev := range s.events {
		if ev.at == t {
			s.credits[ev.target]++
		} else {
			kept = append(kept, ev)
		}
	}
	s.events = kept

	// 2. Head flits reserve next-hop VCs using cycle-start state.
	s.vcAllocate()

	// 3. Switch arbitration: local per-input-port RR then global per-output RR.
	winners := s.switchArbitrate()

	// 4. Winning flits cross, consume credits and schedule credit returns.
	for _, w := range winners {
		s.cross(t, w)
	}

	// 5. Terminal injection at end of cycle (visible to arbitration at t+1).
	s.inject(t)

	return len(winners) > 0
}

type winner struct {
	router, inPort, inVC int
	outPort              int
	downVC               int // -1 when ejecting
}

// vcAllocate reserves downstream input VCs for eligible head flits. Request
// order is deterministic (router, input port, VC ascending); the first
// requester to claim a free VC wins it.
func (s *Simulator) vcAllocate() {
	for r := range s.routers {
		rt := &s.routers[r]
		for p := range rt.inputs {
			for v := range rt.inputs[p].vcs {
				vc := &rt.inputs[p].vcs[v]
				if len(vc.buf) == 0 || vc.buf[0].enteredAt >= s.tick {
					continue
				}
				head := vc.buf[0]
				pk := &s.packets[head.packet]
				hop := len(pk.hopTrace[head.flitIdx])
				h := pk.cfg.Route[hop]
				if h.OutputPort == LocalOut {
					continue // ejection needs no downstream VC
				}
				// VC allocation is a per-flow, per-hop action: the head flit
				// performs it when it reaches this router. By the time body or
				// tail flits reach the buffer head, vc.nextVC must already be
				// set; if not, they simply wait for the head to have run VA.
				if vc.nextVC != -1 {
					continue
				}
				if head.flit != Head {
					continue
				}
				dst, ok := s.fwdTarget(r, h.OutputPort)
				if !ok {
					continue
				}
				drt := &s.routers[dst.router]
				for dv := 0; dv < drt.cfg.VCs; dv++ {
					dvc := &drt.inputs[dst.port].vcs[dv]
					if dvc.assigned {
						continue
					}
					key := creditTarget{router: dst.router, port: dst.port, vc: dv}
					if s.credits[key] <= 0 {
						continue // cannot reserve a VC whose buffer has no credit
					}
					dvc.assigned = true
					dvc.holder = head.packet
					vc.nextVC = dv
					pk.assignedVC[hop] = dv
					break
				}
			}
		}
	}
}

// switchArbitrate runs the two round-robin stages. A losing requester never
// advances a pointer; an output with no requester keeps its pointer too.
func (s *Simulator) switchArbitrate() []winner {
	var wins []winner
	for r := range s.routers {
		rt := &s.routers[r]
		nIn := rt.cfg.Ports + 1
		// localChoice[port] = winning VC index, -1 if this port has no requester.
		localChoice := make([]int, nIn)
		localOut := make([]int, nIn)
		for p := 0; p < nIn; p++ {
			localChoice[p] = -1
			req := s.requestingVCs(r, p)
			if len(req) == 0 {
				continue
			}
			ptr := mod(rt.localRR[p], rt.cfg.VCs)
			chosen := -1
			for k := 0; k < rt.cfg.VCs; k++ {
				cand := mod(ptr+k, rt.cfg.VCs)
				cbuf := rt.inputs[p].vcs[cand].buf
				if len(cbuf) == 0 || cbuf[0].enteredAt >= s.tick {
					continue
				}
				if s.flitReady(r, p, cand) {
					chosen = cand
					break
				}
			}
			if chosen == -1 {
				continue
			}
			localChoice[p] = chosen
			localOut[p] = s.flitOutput(r, p, chosen)
			// Only the winning requester moves the local pointer.
			rt.localRR[p] = mod(chosen+1, rt.cfg.VCs)
		}
		// Global per-output RR over requesting input ports.
		for o := 0; o < nIn; o++ {
			var reqPorts []int
			for p := 0; p < nIn; p++ {
				if localChoice[p] != -1 && localOut[p] == o {
					reqPorts = append(reqPorts, p)
				}
			}
			if len(reqPorts) == 0 {
				continue
			}
			ptr := mod(rt.rr[o], nIn)
			winPort := reqPorts[0]
			// Circular scan: first eligible requester at or after the
			// pointer, wrapping to low indices when the pointer is past them.
			scanPos := 0
			for k := 0; k < nIn; k++ {
				cand := mod(ptr+k, nIn)
				if localChoice[cand] != -1 && localOut[cand] == o {
					winPort = cand
					scanPos = k
					break
				}
			}
			inVC := localChoice[winPort]
			// Advance to the position immediately after the winner in the
			// circular scan order. This guarantees a requester that lost
			// this cycle is the first candidate next cycle, even across a
			// wrap; losers never move the pointer themselves.
			rt.rr[o] = mod(ptr+scanPos+1, nIn)
			downVC := -1
			if o != localPortIndex(rt.cfg) {
				downVC = rt.inputs[winPort].vcs[inVC].nextVC
			}
			wins = append(wins, winner{
				router: r, inPort: winPort, inVC: inVC,
				outPort: o, downVC: downVC,
			})
		}
	}
	return wins
}

// requestingVCs lists VCs whose buffer head holds a flit arbitrable this
// cycle (one that entered before the current cycle).
func (s *Simulator) requestingVCs(r, p int) []int {
	rt := &s.routers[r]
	var out []int
	for v := range rt.inputs[p].vcs {
		buf := rt.inputs[p].vcs[v].buf
		if len(buf) > 0 && buf[0].enteredAt < s.tick {
			out = append(out, v)
		}
	}
	return out
}

// flitOutput returns the output port index (array index; local port last) the
// buffer-head flit at (r,p,v) wants.
func (s *Simulator) flitOutput(r, p, v int) int {
	rt := &s.routers[r]
	e := rt.inputs[p].vcs[v].buf[0]
	pk := &s.packets[e.packet]
	hop := len(pk.hopTrace[e.flitIdx])
	out := pk.cfg.Route[hop].OutputPort
	if out == LocalOut {
		return localPortIndex(rt.cfg)
	}
	return out
}

// flitReady reports whether the buffer-head flit at (r,p,v) can use a switch
// grant this cycle, given cycle-start credits and reservations.
func (s *Simulator) flitReady(r, p, v int) bool {
	rt := &s.routers[r]
	vc := &rt.inputs[p].vcs[v]
	e := vc.buf[0]
	pk := &s.packets[e.packet]
	hop := len(pk.hopTrace[e.flitIdx])
	h := pk.cfg.Route[hop]
	if h.OutputPort == LocalOut {
		return true // ejection never blocks
	}
	if vc.nextVC == -1 {
		return false // head lost VC allocation; body/tail wait for it
	}
	dst, ok := s.fwdTarget(r, h.OutputPort)
	if !ok {
		return false
	}
	key := creditTarget{router: dst.router, port: dst.port, vc: vc.nextVC}
	return s.credits[key] > 0
}

func (s *Simulator) fwdTarget(r, outPort int) (linkTarget, bool) {
	m := s.fwd[r]
	if m == nil {
		return linkTarget{}, false
	}
	d, ok := m[outPort]
	return d, ok
}

// cross moves one winning flit across its output port.
func (s *Simulator) cross(t int, w winner) {
	rt := &s.routers[w.router]
	vc := &rt.inputs[w.inPort].vcs[w.inVC]
	e := vc.buf[0]
	pk := &s.packets[e.packet]
	hop := len(pk.hopTrace[e.flitIdx])
	routeOut := pk.cfg.Route[hop].OutputPort

	rec := HopCross{
		Cycle:        t,
		Router:       w.router,
		InputPort:    w.inPort,
		OutputPort:   routeOut,
		DownstreamVC: -1,
	}

	var dst linkTarget
	if routeOut == LocalOut {
		// Ejection: flit leaves the network.
		pk.hopTrace[e.flitIdx] = append(pk.hopTrace[e.flitIdx], rec)
		vc.buf = vc.buf[1:]
		if s.isTail(e.packet, e.flitIdx) {
			pk.delivered = true
			pk.delivCycle = t
			vc.assigned = false
			vc.holder = -1
			vc.nextVC = -1
		}
	} else {
		dst, _ = s.fwdTarget(w.router, routeOut)
		rec.DownstreamVC = w.downVC
		pk.hopTrace[e.flitIdx] = append(pk.hopTrace[e.flitIdx], rec)
		key := creditTarget{router: dst.router, port: dst.port, vc: w.downVC}
		s.credits[key]--
		drt := &s.routers[dst.router]
		incoming := e
		incoming.enteredAt = t
		drt.inputs[dst.port].vcs[w.downVC].buf = append(
			drt.inputs[dst.port].vcs[w.downVC].buf, incoming)
		vc.buf = vc.buf[1:]
		if s.isTail(e.packet, e.flitIdx) {
			// Tail leaving this VC releases the reservation made by the head
			// and clears the per-VC next-hop allocation.
			vc.assigned = false
			vc.holder = -1
			vc.nextVC = -1
		}
	}
	// Buffered credit returns to the upstream sender two cycles later. The
	// pool is always keyed by the VC the flit just popped from: an external
	// input VC refunds the neighboring sender, a local input VC refunds the
	// terminal of this same router.
	s.events = append(s.events, creditEvent{at: t + 2, target: creditTarget{
		router: w.router, port: w.inPort, vc: w.inVC,
	}})
}

// inject offers one flit per terminal at the end of cycle t.
func (s *Simulator) inject(t int) {
	// Newly eligible packets join terminal FIFO queues in id order.
	for pid := range s.packets {
		pk := &s.packets[pid]
		if pk.cfg.InjectAt == t && pk.injected == 0 {
			s.termQueue[pk.cfg.Source] = append(s.termQueue[pk.cfg.Source], pid)
		}
	}
	for r := range s.routers {
		q := s.termQueue[r]
		if len(q) == 0 {
			continue
		}
		pid := q[0]
		pk := &s.packets[pid]
		if pk.injected >= len(pk.cfg.Flits) {
			s.termQueue[r] = q[1:]
			continue
		}
		rt := &s.routers[r]
		lp := localPortIndex(rt.cfg)
		flitIdx := pk.injected
		fl := pk.cfg.Flits[flitIdx]
		inVC := pk.localVC
		if fl == Head {
			// Lowest free local VC with available credit.
			chosen := -1
			for v := 0; v < rt.cfg.VCs; v++ {
				if rt.inputs[lp].vcs[v].assigned {
					continue
				}
				key := creditTarget{router: r, port: lp, vc: v}
				if s.credits[key] > 0 {
					chosen = v
					break
				}
			}
			if chosen == -1 {
				continue // head blocked; FIFO blocks later packets too
			}
			inVC = chosen
			pk.localVC = chosen
			lvc := &rt.inputs[lp].vcs[chosen]
			lvc.assigned = true
			lvc.holder = pid
			lvc.nextVC = -1 // first-hop allocation happens in vcAllocate
		} else {
			if inVC < 0 {
				continue
			}
			key := creditTarget{router: r, port: lp, vc: inVC}
			if s.credits[key] <= 0 {
				continue
			}
		}
		key := creditTarget{router: r, port: lp, vc: inVC}
		s.credits[key]--
		rt.inputs[lp].vcs[inVC].buf = append(rt.inputs[lp].vcs[inVC].buf, bufEntry{
			packet: pid, flitIdx: flitIdx, flit: fl, enteredAt: t,
		})
		pk.injected++
		if pk.injected >= len(pk.cfg.Flits) {
			s.termQueue[r] = q[1:]
		}
	}
}

func (s *Simulator) allDone() bool {
	for i := range s.packets {
		if !s.packets[i].delivered {
			return false
		}
	}
	return true
}

// workInNetwork reports whether at least one flit currently occupies a router
// input buffer (as opposed to waiting at a terminal).
func (s *Simulator) workInNetwork() bool {
	for r := range s.routers {
		for p := range s.routers[r].inputs {
			for v := range s.routers[r].inputs[p].vcs {
				if len(s.routers[r].inputs[p].vcs[v].buf) > 0 {
					return true
				}
			}
		}
	}
	return false
}

// hasArbitrableFlit reports whether some buffered flit entered before cycle t
// and therefore already had at least one arbitration opportunity.
func (s *Simulator) hasArbitrableFlit(t int) bool {
	for r := range s.routers {
		for p := range s.routers[r].inputs {
			for v := range s.routers[r].inputs[p].vcs {
				for _, e := range s.routers[r].inputs[p].vcs[v].buf {
					if e.enteredAt < t {
						return true
					}
				}
			}
		}
	}
	return false
}

// diagnose builds the wait-for graph of a zero-progress cycle.
func (s *Simulator) diagnose(t int) StallSnapshot {
	snap := StallSnapshot{Cycle: t}
	edgeSeen := make(map[[2]int]bool)
	// pid maps an internal packet index to its configured packet ID so the
	// exported wait-for graph speaks the caller's identifiers.
	pid := func(internal int) int { return s.packets[internal].cfg.ID }
	// addEdge records a wait relation. Self waits (a packet blocked on a VC
	// it itself holds) are kept with From==To; they participate in cycle
	// analysis as length-one cycles.
	addEdge := func(from, to int, reason, resource string, pending bool) {
		from, to = pid(from), pid(to)
		key := [2]int{from, to}
		if edgeSeen[key] {
			return
		}
		edgeSeen[key] = true
		snap.Edges = append(snap.Edges, WaitEdge{
			From: from, To: to, Reason: reason, Resource: resource,
			PendingCredit: pending,
		})
		if pending {
			snap.PendingCredits++
		}
	}

	// Flits blocked inside router input buffers.
	for r := range s.routers {
		rt := &s.routers[r]
		for p := range rt.inputs {
			for v := range rt.inputs[p].vcs {
				vc := &rt.inputs[p].vcs[v]
				if len(vc.buf) == 0 {
					continue
				}
				e := vc.buf[0]
				pk := &s.packets[e.packet]
				hop := len(pk.hopTrace[e.flitIdx])
				h := pk.cfg.Route[hop]
				res := fmt.Sprintf("r%d.inp%d.vc%d", r, p, v)
				if h.OutputPort == LocalOut {
					// An ejection-ready flit cannot stall on a downstream
					// resource. Its only contribution is an in-flight credit
					// for the VC it currently occupies.
					if s.hasPendingCredit(r, p, v) {
						snap.PendingCredits++
					}
					continue
				}
				dst, ok := s.fwdTarget(r, h.OutputPort)
				if !ok {
					continue
				}
				drt := &s.routers[dst.router]
				if vc.nextVC == -1 {
					// VC allocation failed. A downstream VC is either reserved
					// by another packet (or itself, for a later flit of the
					// same packet), or free but momentarily without a buffer
					// credit whose return is in flight.
					for dv := 0; dv < drt.cfg.VCs; dv++ {
						dvc := &drt.inputs[dst.port].vcs[dv]
						ckey := creditTarget{router: dst.router, port: dst.port, vc: dv}
						pending := s.hasPendingCredit(dst.router, dst.port, dv)
						resName := fmt.Sprintf("r%d.inp%d.vc%d", dst.router, dst.port, dv)
						if dvc.assigned {
							addEdge(e.packet, dvc.holder, "vc-reserved", resName, pending)
						} else if s.credits[ckey] <= 0 && len(dvc.buf) > 0 {
							addEdge(e.packet, dvc.buf[0].packet, "vc-credit-return",
								resName, pending)
						}
					}
					continue
				}
				dv := vc.nextVC
				if dv < 0 {
					continue
				}
				key := creditTarget{router: dst.router, port: dst.port, vc: dv}
				if s.credits[key] > 0 {
					continue // would have moved; defensive
				}
				holder := drt.inputs[dst.port].vcs[dv].holder
				pending := s.hasPendingCredit(dst.router, dst.port, dv)
				addEdge(e.packet, holder, "buffer-credit", res, pending)
			}
		}
	}

	// Flits still held at terminal injection queues.
	for r, q := range s.termQueue {
		if len(q) == 0 {
			continue
		}
		qHead := q[0]
		pk := &s.packets[qHead]
		rt := &s.routers[r]
		lp := localPortIndex(rt.cfg)
		if pk.injected == 0 {
			// Head needs a free local VC with a usable credit.
			for dv := 0; dv < rt.cfg.VCs; dv++ {
				dvc := &rt.inputs[lp].vcs[dv]
				ckey := creditTarget{router: r, port: lp, vc: dv}
				pending := s.hasPendingCredit(r, lp, dv)
				resName := fmt.Sprintf("r%d.local.vc%d", r, dv)
				if dvc.assigned {
					addEdge(qHead, dvc.holder, "inject-vc-reserved", resName, pending)
				} else if s.credits[ckey] <= 0 && len(dvc.buf) > 0 {
					addEdge(qHead, dvc.buf[0].packet, "inject-credit-return",
						resName, pending)
				}
			}
		} else {
			// Body/tail waiting at the terminal for a credit on the local VC
			// the head already reserved (possibly for this very packet).
			dv := pk.localVC
			key := creditTarget{router: r, port: lp, vc: dv}
			if s.credits[key] <= 0 {
				holder := rt.inputs[lp].vcs[dv].holder
				pending := s.hasPendingCredit(r, lp, dv)
				addEdge(qHead, holder, "inject-buffer-credit",
					fmt.Sprintf("r%d.local.vc%d", r, dv), pending)
			}
		}
	}

	snap.CycleChain = findCycle(snap.Edges)
	switch {
	case len(snap.CycleChain) > 0 && snap.PendingCredits == 0:
		snap.Kind = StallCyclic
	case len(snap.CycleChain) > 0:
		// A cycle exists, but in-flight credits can break it: treat the
		// immediate diagnosis as credit-pending; a second idle cycle with no
		// progress promotes it to a deadlock verdict.
		snap.Kind = StallCreditPending
	case snap.PendingCredits > 0:
		snap.Kind = StallCreditPending
	default:
		snap.Kind = StallNoCycleNoCredit
	}
	return snap
}

func (s *Simulator) hasPendingCredit(r, port, vc int) bool {
	for _, ev := range s.events {
		if ev.target.router == r && ev.target.port == port && ev.target.vc == vc {
			return true
		}
	}
	return false
}

// findCycle returns the packet ids of one wait-for cycle, preferring a cycle
// of at least two distinct packets over a self-loop. Returns nil if acyclic.
func findCycle(edges []WaitEdge) []int {
	adj := make(map[int][]int)
	var selfLoops []int
	for _, e := range edges {
		if e.From == e.To {
			selfLoops = append(selfLoops, e.From)
			continue
		}
		adj[e.From] = append(adj[e.From], e.To)
	}
	const (
		white = 0
		gray  = 1
		black = 2
	)
	color := make(map[int]int)
	var stack []int
	var dfs func(u int) []int
	dfs = func(u int) []int {
		color[u] = gray
		stack = append(stack, u)
		for _, v := range adj[u] {
			if color[v] == white {
				if c := dfs(v); c != nil {
					return c
				}
			} else if color[v] == gray {
				for i, n := range stack {
					if n == v {
						return append([]int(nil), stack[i:]...)
					}
				}
			}
		}
		stack = stack[:len(stack)-1]
		color[u] = black
		return nil
	}
	var nodes []int
	seen := make(map[int]bool)
	for _, e := range edges {
		if !seen[e.From] {
			seen[e.From] = true
			nodes = append(nodes, e.From)
		}
	}
	for _, n := range nodes {
		if c := dfs(n); c != nil {
			return c
		}
	}
	if len(selfLoops) > 0 {
		return []int{selfLoops[0]}
	}
	return nil
}

func (s *Simulator) export() *Result {
	res := &Result{
		CyclesRan:  s.cycles,
		Halted:     s.halted,
		HaltReason: s.haltReason,
	}
	for i := range s.packets {
		pk := &s.packets[i]
		pr := PacketResult{
			PacketID:       pk.cfg.ID,
			Delivered:      pk.delivered,
			DeliveredCycle: pk.delivCycle,
			InjectedFlits:  pk.injected,
			HopTrace:       pk.hopTrace,
			AssignedVC:     append([]int(nil), pk.assignedVC...),
		}
		res.Packets = append(res.Packets, pr)
	}
	for r := range s.routers {
		rt := &s.routers[r]
		rs := RouterState{Router: r, RRPointer: append([]int(nil), rt.rr...)}
		for p := range rt.inputs {
			ps := PortState{}
			for v := range rt.inputs[p].vcs {
				vc := &rt.inputs[p].vcs[v]
				holderID := -1
				if vc.holder != -1 {
					holderID = s.packets[vc.holder].cfg.ID
				}
				st := VCState{Occupancy: len(vc.buf), Holder: holderID,
					HeadPacket: -1, HeadFlit: -1}
				if len(vc.buf) > 0 {
					// Report the configured packet ID, not the internal index.
					st.HeadPacket = s.packets[vc.buf[0].packet].cfg.ID
					st.HeadFlit = vc.buf[0].flitIdx
				}
				ps.VCs = append(ps.VCs, st)
			}
			rs.Inputs = append(rs.Inputs, ps)
		}
		res.Routers = append(res.Routers, rs)
	}
	res.Stalls = append([]StallSnapshot(nil), s.stalls...)
	return res
}
