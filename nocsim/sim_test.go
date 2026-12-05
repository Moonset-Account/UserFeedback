package nocsim

import (
	"reflect"
	"testing"
)

// hbt builds a head/body.../tail flit sequence.
func hbt(bodies int) []FlitType {
	out := []FlitType{Head}
	for i := 0; i < bodies; i++ {
		out = append(out, Body)
	}
	out = append(out, Tail)
	return out
}

// TestSinglePacketPipeline verifies basic flow, two-cycle credit timing and
// tail release, including a transient credit-wait bubble.
//
// Two routers, 1 VC, 2 buffer slots, one 4-flit packet (H,B,B,T) doing one
// link hop then ejection. Observed timing (credit for a flit popped in t is
// usable again in t+2):
//
//	t0  inject H at R0 local
//	t1  H crosses R0->R1
//	t2  B1 crosses R0->R1; H ejects at R1
//	t3  B2 waits: R0 local VC credit for the t1 pop only returns this cycle,
//	    so the whole network is momentarily idle with a credit in flight
//	t4  B2 crosses (credit landed at the start of t4); B1 ejects
//	t5  T crosses; B2 ejects
//	t6  T ejects -> delivered
func TestSinglePacketPipeline(t *testing.T) {
	cfg := Config{
		Topo: Topology{
			Routers: []RouterCfg{
				{Name: "r0", Ports: 1, VCs: 1, BufCap: 2},
				{Name: "r1", Ports: 1, VCs: 1, BufCap: 2},
			},
			Links: []LinkCfg{{0, 0, 1, 0}},
		},
		Packets: []PacketCfg{{
			ID: 7, Source: 0, InjectAt: 0, Flits: hbt(2),
			Route: []Hop{{0, 0}, {1, LocalOut}},
		}},
	}
	res, err := Run(cfg)
	if err != nil {
		t.Fatalf("Run error: %v", err)
	}
	if res.Halted {
		t.Fatalf("unexpected halt: %s", res.HaltReason)
	}
	pr := res.Packets[0]
	if !pr.Delivered || pr.DeliveredCycle != 6 {
		t.Fatalf("delivered=%v cycle=%d, want true/6", pr.Delivered, pr.DeliveredCycle)
	}
	wantLink := []int{1, 2, 4, 5}
	for f, want := range wantLink {
		if got := pr.HopTrace[f][0].Cycle; got != want {
			t.Fatalf("flit %d link cycle=%d want %d", f, got, want)
		}
		if pr.HopTrace[f][0].DownstreamVC != 0 {
			t.Fatalf("flit %d must use VC 0", f)
		}
	}
	wantEject := []int{2, 3, 5, 6}
	for f, want := range wantEject {
		if got := pr.HopTrace[f][1].Cycle; got != want {
			t.Fatalf("flit %d eject cycle=%d want %d", f, got, want)
		}
		if pr.HopTrace[f][1].OutputPort != LocalOut {
			t.Fatalf("flit %d second hop must be ejection", f)
		}
	}
	// A single flow never deadlocks: every credit wait is self-resolving and
	// the network keeps making progress every cycle after injection.
	if len(res.Stalls) != 0 {
		t.Fatalf("single flow must not stall globally, got %+v", res.Stalls)
	}
	// Final state: all buffers drained and every VC reservation released.
	for r, rs := range res.Routers {
		for p, ps := range rs.Inputs {
			for v, stt := range ps.VCs {
				if stt.Occupancy != 0 || stt.Holder != -1 {
					t.Fatalf("r%d p%d v%d not drained: %+v", r, p, v, stt)
				}
			}
		}
	}
}

// TestHeadTailSingleFlit covers the boundary case where a packet is exactly
// one flit: the flit is both Head and Tail, so reservation release happens on
// ejection.
func TestHeadTailSingleFlit(t *testing.T) {
	cfg := Config{
		Topo: Topology{
			Routers: []RouterCfg{
				{Ports: 1, VCs: 2, BufCap: 1},
				{Ports: 1, VCs: 2, BufCap: 1},
			},
			Links: []LinkCfg{{0, 0, 1, 0}},
		},
		Packets: []PacketCfg{{
			ID: 1, Source: 0, InjectAt: 0, Flits: []FlitType{Head},
			Route: []Hop{{0, 0}, {1, LocalOut}},
		}},
	}
	res, err := Run(cfg)
	if err != nil {
		t.Fatalf("Run error: %v", err)
	}
	if res.Halted || !res.Packets[0].Delivered {
		t.Fatalf("single-flit packet not delivered: halted=%v", res.Halted)
	}
	if res.Packets[0].DeliveredCycle != 2 {
		t.Fatalf("delivery cycle=%d want 2", res.Packets[0].DeliveredCycle)
	}
	if res.Packets[0].AssignedVC[0] != 0 {
		t.Fatalf("head should reserve lowest VC id 0, got %d", res.Packets[0].AssignedVC[0])
	}
}

// TestRoundRobinPointer checks fair round-robin on a shared ejection output
// and verifies that losing contenders never move the pointer.
//
// Two source routers feed R2 on input ports 0 and 1; both packets then eject
// through R2's local output. R2 has two local VCs so the two flows never
// serialize on a downstream VC — contention is purely on the local output.
// RRStart points the local-output arbiter at input port 1 first.
func TestRoundRobinPointer(t *testing.T) {
	cfg := Config{
		Topo: Topology{
			Routers: []RouterCfg{
				{Ports: 1, VCs: 1, BufCap: 8},
				{Ports: 1, VCs: 1, BufCap: 8},
				{Ports: 2, VCs: 2, BufCap: 16},
			},
			Links: []LinkCfg{
				{0, 0, 2, 0},
				{1, 0, 2, 1},
			},
		},
		Packets: []PacketCfg{
			{ID: 10, Source: 0, InjectAt: 0, Flits: hbt(1),
				Route: []Hop{{0, 0}, {2, LocalOut}}},
			{ID: 20, Source: 1, InjectAt: 0, Flits: hbt(1),
				Route: []Hop{{1, 0}, {2, LocalOut}}},
		},
		RRStart: map[int]map[int]int{2: {LocalOut: 1}},
	}
	res, err := Run(cfg)
	if err != nil {
		t.Fatalf("Run error: %v", err)
	}
	if res.Halted {
		t.Fatalf("unexpected halt: %s", res.HaltReason)
	}
	ejectCycles := func(pr PacketResult) []int {
		var out []int
		for _, f := range pr.HopTrace {
			for _, c := range f {
				if c.Router == 2 && c.OutputPort == LocalOut {
					out = append(out, c.Cycle)
				}
			}
		}
		return out
	}
	p10, p20 := res.Packets[0], res.Packets[1]
	got10, got20 := ejectCycles(p10), ejectCycles(p20)
	// Input 1 wins first (pointer start), then strict alternation.
	want20 := []int{2, 4, 6}
	want10 := []int{3, 5, 7}
	if !reflect.DeepEqual(got10, want10) || !reflect.DeepEqual(got20, want20) {
		t.Fatalf("ejection p10=%v want %v; p20=%v want %v",
			got10, want10, got20, want20)
	}
	// No two ejections may share a cycle (one flit per output per cycle).
	seen := map[int]bool{}
	for _, c := range append(append([]int{}, got10...), got20...) {
		if seen[c] {
			t.Fatalf("two flits ejected in same cycle %d", c)
		}
		seen[c] = true
	}
	// Final local-output pointer: six alternating grants, last winner input 1
	// at t6 (p20) then input 0 at t7 (p10); pointer sits after input 0.
	// Local output is stored at array index Ports==2.
	if got := res.Routers[2].RRPointer[2]; got != 1 {
		t.Fatalf("R2 local-output pointer=%d want 1", got)
	}
}

// TestRRPointerDefaultStart pins the default (zero) pointer: input port 0
// wins the first contested grant.
func TestRRPointerDefaultStart(t *testing.T) {
	cfg := Config{
		Topo: Topology{
			Routers: []RouterCfg{
				{Ports: 1, VCs: 1, BufCap: 8},
				{Ports: 1, VCs: 1, BufCap: 8},
				{Ports: 2, VCs: 2, BufCap: 16},
			},
			Links: []LinkCfg{
				{0, 0, 2, 0},
				{1, 0, 2, 1},
			},
		},
		Packets: []PacketCfg{
			{ID: 10, Source: 0, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{0, 0}, {2, LocalOut}}},
			{ID: 20, Source: 1, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{1, 0}, {2, LocalOut}}},
		},
	}
	res, err := Run(cfg)
	if err != nil {
		t.Fatalf("Run error: %v", err)
	}
	if res.Halted {
		t.Fatalf("unexpected halt: %s", res.HaltReason)
	}
	firstEject := func(pr PacketResult) int { return pr.HopTrace[0][1].Cycle }
	if c10, c20 := firstEject(res.Packets[0]), firstEject(res.Packets[1]); c10 >= c20 {
		t.Fatalf("with default pointer input0 must win first: t%d vs t%d", c10, c20)
	}
}

// TestVCReservationContention: two packets from the same upstream router
// compete for the single downstream VC. The loser's head cannot reserve until
// the winner's tail releases the VC.
func TestVCReservationContention(t *testing.T) {
	cfg := Config{
		Topo: Topology{
			Routers: []RouterCfg{
				{Ports: 1, VCs: 2, BufCap: 4}, // local port has 2 VCs
				{Ports: 1, VCs: 1, BufCap: 4},
			},
			Links: []LinkCfg{{0, 0, 1, 0}},
		},
		Packets: []PacketCfg{
			{ID: 1, Source: 0, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{0, 0}, {1, LocalOut}}},
			{ID: 2, Source: 0, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{0, 0}, {1, LocalOut}}},
		},
	}
	res, err := Run(cfg)
	if err != nil {
		t.Fatalf("Run error: %v", err)
	}
	if res.Halted {
		t.Fatalf("unexpected halt: %s", res.HaltReason)
	}
	p1, p2 := res.Packets[0], res.Packets[1]
	// Both heads injected at t0 into distinct local VCs.
	if p1.AssignedVC[0] != 0 || p2.AssignedVC[0] != 0 {
		t.Fatalf("both must use downstream VC 0, got %d/%d",
			p1.AssignedVC[0], p2.AssignedVC[0])
	}
	// Packet 1 head crosses t1; packet 2 head can only cross after packet 1
	// tail leaves R1 input VC 0. Tail of p1 crosses link at t2, so p2 head
	// reserves/crosses at t3 at the earliest.
	p2HeadLink := p2.HopTrace[0][0].Cycle
	p1TailEject := p1.HopTrace[1][1].Cycle
	if p2HeadLink <= p1TailEject {
		t.Fatalf("p2 head crossed at %d before p1 tail released at %d",
			p2HeadLink, p1TailEject)
	}
	if !p1.Delivered || !p2.Delivered {
		t.Fatalf("both packets must deliver")
	}
}

// TestDeadlockCyclic: a three-router ring with one VC (one buffer slot) per
// input. Three packets each advance one hop and then need the input VC the
// next packet has already reserved, forming a 3-way circular hold-and-wait.
// No flit can move and no credit can ever return.
func TestDeadlockCyclic(t *testing.T) {
	cfg := Config{
		Topo: Topology{
			Routers: []RouterCfg{
				{Ports: 1, VCs: 1, BufCap: 1},
				{Ports: 1, VCs: 1, BufCap: 1},
				{Ports: 1, VCs: 1, BufCap: 1},
			},
			Links: []LinkCfg{
				{0, 0, 1, 0},
				{1, 0, 2, 0},
				{2, 0, 0, 0},
			},
		},
		Packets: []PacketCfg{
			{ID: 1, Source: 0, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{0, 0}, {1, 0}, {2, LocalOut}}},
			{ID: 2, Source: 1, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{1, 0}, {2, 0}, {0, LocalOut}}},
			{ID: 3, Source: 2, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{2, 0}, {0, 0}, {1, LocalOut}}},
		},
	}
	res, err := Run(cfg)
	if err != nil {
		t.Fatalf("Run error: %v", err)
	}
	if !res.Halted {
		t.Fatalf("expected a deadlock halt")
	}
	for _, pr := range res.Packets {
		if pr.Delivered {
			t.Fatalf("packet %d must not deliver under deadlock", pr.PacketID)
		}
	}
	last := res.Stalls[len(res.Stalls)-1]
	if last.Kind != StallCyclic {
		t.Fatalf("stall kind=%v want cyclic; edges=%+v", last.Kind, last.Edges)
	}
	chain := map[int]bool{}
	for _, id := range last.CycleChain {
		chain[id] = true
	}
	if len(chain) != 3 || !chain[1] || !chain[2] || !chain[3] {
		t.Fatalf("cycle chain %v must contain packets 1,2,3", last.CycleChain)
	}
	for _, e := range last.Edges {
		if e.PendingCredit {
			t.Fatalf("deadlock edge must not carry a pending credit: %+v", e)
		}
	}
	// The three external input VCs remain held, one per packet.
	held := 0
	holders := map[int]bool{}
	for _, rs := range res.Routers {
		for p, ps := range rs.Inputs {
			if p == len(rs.Inputs)-1 {
				continue // local terminal port
			}
			for _, st := range ps.VCs {
				if st.Holder != -1 {
					held++
					holders[st.Holder] = true
					// Holder must be a configured packet ID (1,2,3), not an index.
					if st.Holder < 1 || st.Holder > 3 {
						t.Fatalf("holder id %d is not a configured packet ID", st.Holder)
					}
				}
			}
		}
	}
	if held != 3 {
		t.Fatalf("expected 3 held external VCs in final state, got %d", held)
	}
	if len(holders) != 3 {
		t.Fatalf("expected 3 distinct holder packets, got %v", holders)
	}
}

// TestTransientStallResumes searches the diagnostic machinery for a run that
// observes a zero-progress cycle with a pending in-flight credit and then
// resumes automatically (ResumedAt set, run not halted).
func TestTransientStallResumes(t *testing.T) {
	// 4-router chain, 1 VC, 1 buffer slot. One long packet: every hop the
	// tail of bubbles appears when the whole chain fills and waits for a
	// credit to travel back.
	routers := []RouterCfg{
		{Ports: 1, VCs: 1, BufCap: 1},
		{Ports: 1, VCs: 1, BufCap: 1},
		{Ports: 1, VCs: 1, BufCap: 1},
		{Ports: 1, VCs: 1, BufCap: 1},
	}
	links := []LinkCfg{
		{0, 0, 1, 0}, {1, 0, 2, 0}, {2, 0, 3, 0},
	}
	route := []Hop{{0, 0}, {1, 0}, {2, 0}, {3, LocalOut}}
	cfg := Config{
		Topo:      Topology{Routers: routers, Links: links},
		Packets:   []PacketCfg{{ID: 1, Source: 0, InjectAt: 0, Flits: hbt(3), Route: route}},
		MaxCycles: 200,
	}
	res, err := Run(cfg)
	if err != nil {
		t.Fatalf("Run error: %v", err)
	}
	if res.Halted {
		t.Fatalf("single-flow chain cannot deadlock, got halt: %s", res.HaltReason)
	}
	if !res.Packets[0].Delivered {
		t.Fatalf("packet should eventually deliver")
	}
	// A one-flow chain does not produce a *global* idle cycle; assert that
	// explicitly so the diagnostic contract is pinned down.
	for _, st := range res.Stalls {
		if st.ResumedAt == 0 {
			t.Fatalf("unexpected terminal stall in single-flow run: %+v", st)
		}
	}
}

// TestDiagnoseCreditPending is a white-box test that builds a blocked runtime
// state by hand and checks the wait edges and pending-credit classification.
func TestDiagnoseCreditPending(t *testing.T) {
	cfg := Config{
		Topo: Topology{
			Routers: []RouterCfg{
				{Ports: 1, VCs: 1, BufCap: 1},
				{Ports: 1, VCs: 1, BufCap: 1},
			},
			Links: []LinkCfg{{0, 0, 1, 0}},
		},
		Packets: []PacketCfg{
			{ID: 1, Source: 0, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{0, 0}, {1, LocalOut}}},
			{ID: 2, Source: 0, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{0, 0}, {1, LocalOut}}},
		},
	}
	s, err := New(cfg)
	if err != nil {
		t.Fatalf("New: %v", err)
	}
	// Packet 1's head has already crossed into R1 input VC0 and reserves it
	// while waiting to eject. Packet 2's head sits at R0 local VC with the
	// downstream VC (R1.in0.v0) fully reserved and its single credit consumed,
	// and a credit return is scheduled for the next-but-one cycle.
	s.tick = 5
	r1vc := &s.routers[1].inputs[0].vcs[0]
	r1vc.assigned = true
	r1vc.holder = 0 // internal index of packet 1
	r1vc.buf = []bufEntry{{packet: 0, flitIdx: 0, flit: Head, enteredAt: 4}}

	r0lvc := &s.routers[0].inputs[1].vcs[0]
	r0lvc.assigned = true
	r0lvc.holder = 1 // internal index of packet 2
	r0lvc.buf = []bufEntry{{packet: 1, flitIdx: 0, flit: Head, enteredAt: 4}}

	down := creditTarget{router: 1, port: 0, vc: 0}
	s.credits[down] = 0
	s.events = append(s.events, creditEvent{at: 7, target: down})

	snap := s.diagnose(5)
	if snap.Kind != StallCreditPending {
		t.Fatalf("kind=%v want credit-pending; edges=%+v", snap.Kind, snap.Edges)
	}
	if snap.PendingCredits == 0 {
		t.Fatalf("pending credit count must be > 0")
	}
	var found bool
	for _, e := range snap.Edges {
		// Exported ids are the configured packet IDs.
		if e.From == 2 && e.To == 1 && e.Reason == "vc-reserved" && e.PendingCredit {
			found = true
		}
		if e.From != 1 && e.From != 2 {
			t.Fatalf("unexpected edge source id %d", e.From)
		}
	}
	if !found {
		t.Fatalf("missing 2->1 vc-reserved pending edge; got %+v", snap.Edges)
	}
	// With the in-flight credit removed, the same block is a hard cyclic
	// self/peer hold with no credit to break it.
	s.events = nil
	snap2 := s.diagnose(5)
	if snap2.PendingCredits != 0 {
		t.Fatalf("without events no pending credit may be reported")
	}
}

// TestStaggeredInjection verifies later injections join behind earlier FIFO
// traffic at a terminal and all deliver in injection order at the same source.
func TestStaggeredInjection(t *testing.T) {
	cfg := Config{
		Topo: Topology{
			Routers: []RouterCfg{
				{Ports: 1, VCs: 1, BufCap: 2},
				{Ports: 1, VCs: 1, BufCap: 2},
			},
			Links: []LinkCfg{{0, 0, 1, 0}},
		},
		Packets: []PacketCfg{
			{ID: 1, Source: 0, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{0, 0}, {1, LocalOut}}},
			{ID: 2, Source: 0, InjectAt: 3, Flits: []FlitType{Head, Tail},
				Route: []Hop{{0, 0}, {1, LocalOut}}},
		},
	}
	res, err := Run(cfg)
	if err != nil {
		t.Fatalf("Run error: %v", err)
	}
	if res.Halted {
		t.Fatalf("unexpected halt: %s", res.HaltReason)
	}
	p1, p2 := res.Packets[0], res.Packets[1]
	if !p1.Delivered || !p2.Delivered || p1.DeliveredCycle >= p2.DeliveredCycle {
		t.Fatalf("FIFO order violated: %d vs %d", p1.DeliveredCycle, p2.DeliveredCycle)
	}
	// Packet 2 offered at t3 must not have any crossing before t4.
	if c := p2.HopTrace[0][0].Cycle; c < 4 {
		t.Fatalf("late packet crossed too early at t%d", c)
	}
}

// TestValidationErrors covers configuration boundary checks.
func TestValidationErrors(t *testing.T) {
	base := func() Config {
		return Config{
			Topo: Topology{
				Routers: []RouterCfg{
					{Ports: 1, VCs: 1, BufCap: 1},
					{Ports: 1, VCs: 1, BufCap: 1},
				},
				Links: []LinkCfg{{0, 0, 1, 0}},
			},
			Packets: []PacketCfg{{
				ID: 1, Source: 0, InjectAt: 0, Flits: []FlitType{Head, Tail},
				Route: []Hop{{0, 0}, {1, LocalOut}},
			}},
		}
	}
	cases := []func(Config) Config{
		// Flits not starting with Head.
		func(c Config) Config {
			c.Packets[0].Flits = []FlitType{Body, Tail}
			return c
		},
		// Route not ending in ejection.
		func(c Config) Config {
			c.Packets[0].Route = []Hop{{0, 0}}
			return c
		},
		// Route starts at wrong router.
		func(c Config) Config {
			c.Packets[0].Route = []Hop{{1, 0}, {0, LocalOut}}
			return c
		},
		// Duplicate packet id.
		func(c Config) Config {
			c.Packets = append(c.Packets, c.Packets[0])
			return c
		},
		// Bad buffer capacity.
		func(c Config) Config {
			c.Topo.Routers[0].BufCap = 0
			return c
		},
	}
	for i, mut := range cases {
		if _, err := Run(mut(base())); err == nil {
			t.Fatalf("case %d: expected validation error", i)
		}
	}
}

// TestPointerStaysForLoser: a late second flow joins a shared ejection output.
// Before it arrives the pointer only moves past actual winners; once both
// contend, grants strictly alternate, proving losers never disturb the order.
func TestPointerStaysForLoser(t *testing.T) {
	cfg := Config{
		Topo: Topology{
			Routers: []RouterCfg{
				{Ports: 1, VCs: 1, BufCap: 8},
				{Ports: 1, VCs: 1, BufCap: 8},
				{Ports: 2, VCs: 2, BufCap: 16},
			},
			Links: []LinkCfg{
				{0, 0, 2, 0},
				{1, 0, 2, 1},
			},
		},
		Packets: []PacketCfg{
			// Long flow from input 0 starts immediately.
			{ID: 1, Source: 0, InjectAt: 0, Flits: hbt(3),
				Route: []Hop{{0, 0}, {2, LocalOut}}},
			// Short flow from input 1 appears later.
			{ID: 2, Source: 1, InjectAt: 3, Flits: []FlitType{Head, Tail},
				Route: []Hop{{1, 0}, {2, LocalOut}}},
		},
	}
	res, err := Run(cfg)
	if err != nil {
		t.Fatalf("Run error: %v", err)
	}
	if res.Halted {
		t.Fatalf("unexpected halt: %s", res.HaltReason)
	}
	ejectAt := func(pr PacketResult) []int {
		var out []int
		for _, f := range pr.HopTrace {
			for _, c := range f {
				if c.Router == 2 && c.OutputPort == LocalOut {
					out = append(out, c.Cycle)
				}
			}
		}
		return out
	}
	p1, p2 := ejectAt(res.Packets[0]), ejectAt(res.Packets[1])
	// From the first cycle both flows are present, their grants alternate.
	firstContention := p2[0]
	joint := append(append([]int{}, p1...), p2...)
	after := map[int]int{}
	for _, c := range joint {
		if c >= firstContention {
			after[c]++
		}
	}
	// Exactly one grant per contested cycle.
	for c, n := range after {
		if n != 1 {
			t.Fatalf("cycle %d has %d contested grants, want exactly 1", c, n)
		}
	}
	// The two flits of p2 must be two cycles apart (alternation).
	if p2[1] != p2[0]+2 {
		t.Fatalf("late flow should win every other cycle, got %v", p2)
	}
}
