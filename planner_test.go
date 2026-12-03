package moeprefetch

import (
	"math/big"
	"reflect"
	"testing"
)

func ratNum(n, d int64) *big.Rat { return big.NewRat(n, d) }

func assertRat(t *testing.T, name string, got, want *big.Rat) {
	t.Helper()
	if got.Cmp(want) != 0 {
		t.Fatalf("%s: got %s, want %s", name, got.RatString(), want.RatString())
	}
}

func assertEqualStrings(t *testing.T, name string, got, want []string) {
	t.Helper()
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("%s: got %v, want %v", name, got, want)
	}
}

func contains(s []string, v string) bool {
	for _, x := range s {
		if x == v {
			return true
		}
	}
	return false
}

func countEvents(tr *Trace, kind string) int {
	c := 0
	for _, ev := range tr.Events {
		if ev.Kind == kind {
			c++
		}
	}
	return c
}

func findEvent(tr *Trace, kind, expert string) (Event, bool) {
	for _, ev := range tr.Events {
		if ev.Kind == kind && (expert == "" || ev.ExpertID == expert) {
			return ev, true
		}
	}
	return Event{}, false
}

// assertTraceInvariants checks the structural rules that every replay must
// obey, independently of the numeric optimum.
func assertTraceInvariants(t *testing.T, tr *Trace, slots int, tree *Tree) {
	t.Helper()
	// Waiting tally equals the number of wait-beat events.
	if countEvents(tr, EventWaitBeat) != tr.TotalWaitingBeats {
		t.Fatalf("wait tally %d != wait-beat events %d\n%s",
			tr.TotalWaitingBeats, countEvents(tr, EventWaitBeat), tr)
	}
	// Every cache snapshot respects the capacity.
	for _, ev := range tr.Events {
		if len(ev.Cache) > slots {
			t.Fatalf("cache overflow at %+v (slots=%d)", ev, slots)
		}
	}
	// Every compute beat happens only while the node's required experts are
	// resident (running experts cannot be evicted).
	nodeReq := map[string]map[string]bool{}
	for _, n := range tree.Nodes {
		m := map[string]bool{}
		for _, e := range n.ExpertIDs {
			m[e] = true
		}
		nodeReq[n.ID] = m
	}
	for _, ev := range tr.Events {
		if ev.Kind != EventComputeBeat {
			continue
		}
		for req := range nodeReq[ev.NodeID] {
			if !contains(ev.Cache, req) {
				t.Fatalf("node %s computed without required expert %s\n%s",
					ev.NodeID, req, tr)
			}
		}
	}
	// CacheAtEnter / CacheAtAnnounce match real event snapshots.
	for nid, want := range tr.CacheAtEnter {
		var snap []string
		for _, ev := range tr.Events {
			if ev.Kind == EventNodeEnter && ev.NodeID == nid {
				snap = ev.Cache
				break
			}
		}
		assertEqualStrings(t, "CacheAtEnter "+nid, snap, want)
	}
	for nid, want := range tr.CacheAtAnnounce {
		var snap []string
		for _, ev := range tr.Events {
			if ev.Kind == EventAnnounce && ev.NodeID == nid {
				snap = ev.Cache
				break
			}
		}
		if snap == nil {
			snap = tr.Events[len(tr.Events)-1].Cache
		}
		assertEqualStrings(t, "CacheAtAnnounce "+nid, snap, want)
	}
	// Channel exclusivity: a named in-flight expert always has time left.
	for _, ev := range tr.Events {
		if ev.InFlight == "" && ev.Remaining != 0 {
			t.Fatalf("idle channel with nonzero remaining: %+v", ev)
		}
	}
	// Timed beats are monotonic.
	lastBeat := -1
	for _, ev := range tr.Events {
		if ev.Beat < lastBeat {
			t.Fatalf("non-monotonic beat: %+v after %d", ev, lastBeat)
		}
		lastBeat = ev.Beat
	}
	// Completed loads always appear in cache afterwards; cancelled experts do
	// not enter cache through that load.
	for _, ev := range tr.Events {
		if ev.Kind == EventLoadComplete && !contains(ev.Cache, ev.ExpertID) {
			t.Fatalf("completed expert %s absent from cache\n%s", ev.ExpertID, tr)
		}
	}
}

// TestSingleNodeLeaf: no routing uncertainty; the required expert is loaded in
// the waiting phase and a leaf's compute window ends the inference.
func TestSingleNodeLeaf(t *testing.T) {
	tree := &Tree{
		Experts: []ExpertSpec{{ID: "A", LoadBeats: 4}},
		Nodes: []NodeSpec{
			{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 3},
		},
		RootID:     "root",
		CacheSlots: 1,
	}
	p, err := Solve(tree)
	if err != nil {
		t.Fatal(err)
	}
	assertRat(t, "expected", p.ExpectedWaiting(), ratNum(4, 1))

	tr, err := p.Replay([]string{"root"})
	if err != nil {
		t.Fatal(err)
	}
	if tr.TotalWaitingBeats != 4 {
		t.Fatalf("replay wait = %d, want 4\n%s", tr.TotalWaitingBeats, tr)
	}
	if countEvents(tr, EventComputeBeat) != 3 {
		t.Fatalf("compute beats = %d, want 3\n%s", countEvents(tr, EventComputeBeat), tr)
	}
	if len(tr.CacheAtEnter["root"]) != 0 {
		t.Fatalf("cache at enter = %v, want empty", tr.CacheAtEnter["root"])
	}
	// An empty cache snapshots as a non-nil empty slice via the event copy.
	if len(tr.CacheAtAnnounce["root"]) != 1 || tr.CacheAtAnnounce["root"][0] != "A" {
		t.Fatalf("cache at announce = %v, want [A]", tr.CacheAtAnnounce["root"])
	}
	assertTraceInvariants(t, tr, 1, tree)
}

// TestSharedPrefetchExpectation: before the announcement both successors share
// the root's loading decisions. Prefetching the longer branch expert during the
// compute window minimizes expected waiting.
func TestSharedPrefetchExpectation(t *testing.T) {
	tree := &Tree{
		Experts: []ExpertSpec{
			{ID: "A", LoadBeats: 5},
			{ID: "B", LoadBeats: 8},
			{ID: "C", LoadBeats: 6},
		},
		Nodes: []NodeSpec{
			{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 10, Children: []ChildSpec{
				{NodeID: "b", ProbNum: 1, ProbDen: 2},
				{NodeID: "c", ProbNum: 1, ProbDen: 2},
			}},
			{ID: "b", ExpertIDs: []string{"B"}, ComputeBeats: 1},
			{ID: "c", ExpertIDs: []string{"C"}, ComputeBeats: 1},
		},
		RootID:     "root",
		CacheSlots: 3,
	}
	p, err := Solve(tree)
	if err != nil {
		t.Fatal(err)
	}
	// Root A costs 5 wait beats. The 10-beat compute window then prefetches B
	// (8 beats) and starts C for the remaining 2 beats, so C is 2/6 loaded at
	// announcement with 4 beats left. Branch b finds B resident (0 extra wait);
	// branch c continues C for 4 beats. Expectation = 5 + (0+4)/2 = 7.
	assertRat(t, "expected", p.ExpectedWaiting(), ratNum(7, 1))

	trB, err := p.Replay([]string{"root", "b"})
	if err != nil {
		t.Fatal(err)
	}
	if trB.TotalWaitingBeats != 5 {
		t.Fatalf("branch b wait = %d, want 5\n%s", trB.TotalWaitingBeats, trB)
	}
	if countEvents(trB, EventLoadCancel) != 0 {
		t.Fatalf("branch b unexpectedly cancelled a load\n%s", trB)
	}
	trC, err := p.Replay([]string{"root", "c"})
	if err != nil {
		t.Fatal(err)
	}
	if trC.TotalWaitingBeats != 9 {
		t.Fatalf("branch c wait = %d, want 9\n%s", trC.TotalWaitingBeats, trC)
	}
	// B remains cached at announcement: pre-announcement decisions are shared
	// and not retroactively undone.
	ev, ok := findEvent(trC, EventAnnounce, "")
	if !ok || !contains(ev.Cache, "B") {
		t.Fatalf("announcement cache missing shared expert B\n%s", trC)
	}
	assertTraceInvariants(t, trB, 3, tree)
	assertTraceInvariants(t, trC, 3, tree)
}

// TestInFlightAcrossAnnouncement: a load still running at announcement carries
// into the child. The matching child continues it (free); the other child
// cancels it (spent beats sunk, no refund) and loads its own expert.
func TestInFlightAcrossAnnouncement(t *testing.T) {
	tree := &Tree{
		Experts: []ExpertSpec{
			{ID: "A", LoadBeats: 4},
			{ID: "B", LoadBeats: 10},
			{ID: "C", LoadBeats: 2},
		},
		Nodes: []NodeSpec{
			{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 6, Children: []ChildSpec{
				{NodeID: "b", ProbNum: 1, ProbDen: 2},
				{NodeID: "c", ProbNum: 1, ProbDen: 2},
			}},
			{ID: "b", ExpertIDs: []string{"B"}, ComputeBeats: 1},
			{ID: "c", ExpertIDs: []string{"C"}, ComputeBeats: 1},
		},
		RootID:     "root",
		CacheSlots: 3,
	}
	p, err := Solve(tree)
	if err != nil {
		t.Fatal(err)
	}
	// Root A: 4 wait beats. Compute window then runs B for 6 of its 10 beats.
	// b continues B: 4 more wait beats. c cancels B and loads C in 2 beats.
	assertRat(t, "expected", p.ExpectedWaiting(), ratNum(14, 2))

	trB, err := p.Replay([]string{"root", "b"})
	if err != nil {
		t.Fatal(err)
	}
	if trB.TotalWaitingBeats != 8 {
		t.Fatalf("branch b wait = %d, want 8\n%s", trB.TotalWaitingBeats, trB)
	}
	if countEvents(trB, EventLoadCancel) != 0 {
		t.Fatalf("branch b should continue, not cancel\n%s", trB)
	}
	if countEvents(trB, EventLoadProgress) < 4 {
		t.Fatalf("branch b should progress the inherited load\n%s", trB)
	}

	trC, err := p.Replay([]string{"root", "c"})
	if err != nil {
		t.Fatal(err)
	}
	if trC.TotalWaitingBeats != 6 {
		t.Fatalf("branch c wait = %d, want 6\n%s", trC.TotalWaitingBeats, trC)
	}
	if countEvents(trC, EventLoadCancel) != 1 {
		t.Fatalf("branch c must cancel exactly once\n%s", trC)
	}
	// The six beats already spent on B are sunk: cancellation itself occupies
	// no beat, so the next timed event keeps the same global beat index.
	cancelIdx := -1
	for i, ev := range trC.Events {
		if ev.Kind == EventLoadCancel && ev.ExpertID == "B" {
			cancelIdx = i
			break
		}
	}
	if cancelIdx < 0 {
		t.Fatalf("missing B cancellation event\n%s", trC)
	}
	cancelEv := trC.Events[cancelIdx]
	for i := cancelIdx + 1; i < len(trC.Events); i++ {
		if trC.Events[i].Kind == EventWaitBeat {
			if trC.Events[i].Beat <= cancelEv.Beat {
				t.Fatalf("cancel unexpectedly consumed a beat\n%s", trC)
			}
			break
		}
	}
	assertTraceInvariants(t, trB, 3, tree)
	assertTraceInvariants(t, trC, 3, tree)
}

// TestEvictionAndPinning: a full cache evicts an idle expert to make room, but
// experts required by the running node are pinned and cannot be evicted.
func TestEvictionAndPinning(t *testing.T) {
	tree := &Tree{
		Experts: []ExpertSpec{
			{ID: "A", LoadBeats: 2},
			{ID: "B", LoadBeats: 2},
			{ID: "C", LoadBeats: 3},
		},
		Nodes: []NodeSpec{
			{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 4, Children: []ChildSpec{
				{NodeID: "leaf", ProbNum: 1, ProbDen: 1},
			}},
			{ID: "leaf", ExpertIDs: []string{"B"}, ComputeBeats: 1},
		},
		RootID:       "root",
		CacheSlots:   2,
		InitialCache: []string{"A", "C"},
	}
	p, err := Solve(tree)
	if err != nil {
		t.Fatal(err)
	}
	// A is pinned (root needs it), so starting B during compute evicts the
	// idle C. B finishes for free; the leaf then waits zero beats.
	assertRat(t, "expected", p.ExpectedWaiting(), ratNum(0, 1))
	tr, err := p.Replay([]string{"root", "leaf"})
	if err != nil {
		t.Fatal(err)
	}
	if tr.TotalWaitingBeats != 0 {
		t.Fatalf("expected zero waiting, got %d\n%s", tr.TotalWaitingBeats, tr)
	}
	ev, ok := findEvent(tr, EventEvict, "C")
	if !ok {
		t.Fatalf("expected idle expert C to be evicted\n%s", tr)
	}
	if contains(ev.Cache, "A") == false {
		t.Fatalf("pinned expert A must survive eviction\n%s", tr)
	}
	if _, bad := findEvent(tr, EventEvict, "A"); bad {
		t.Fatalf("running expert A must never be evicted\n%s", tr)
	}
	assertTraceInvariants(t, tr, 2, tree)
}

// TestChannelSerializes: only one expert occupies the channel at a time and the
// compute window is the only free overlap.
func TestChannelSerializes(t *testing.T) {
	tree := &Tree{
		Experts: []ExpertSpec{
			{ID: "A", LoadBeats: 3},
			{ID: "B", LoadBeats: 2},
		},
		Nodes: []NodeSpec{
			{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 2, Children: []ChildSpec{
				{NodeID: "leaf", ProbNum: 1, ProbDen: 1},
			}},
			{ID: "leaf", ExpertIDs: []string{"B"}, ComputeBeats: 0},
		},
		RootID:     "root",
		CacheSlots: 2,
	}
	p, err := Solve(tree)
	if err != nil {
		t.Fatal(err)
	}
	// A: 3 wait beats. The 2-beat compute window only makes partial progress
	// on B (2 of 2 actually completes exactly at announcement), so the leaf
	// starts with B resident and waits 0.
	assertRat(t, "expected", p.ExpectedWaiting(), ratNum(3, 1))
	tr, err := p.Replay([]string{"root", "leaf"})
	if err != nil {
		t.Fatal(err)
	}
	// The channel is exclusive: whenever a load starts, no other load may be
	// in flight. We reconstruct channel occupancy from the event stream.
	busy := ""
	for _, ev := range tr.Events {
		switch ev.Kind {
		case EventLoadStart:
			if busy != "" {
				t.Fatalf("load %s started while %s still occupies the channel\n%s",
					ev.ExpertID, busy, tr)
			}
			busy = ev.ExpertID
		case EventLoadComplete, EventLoadCancel:
			if busy == "" {
				t.Fatalf("channel event %s with no occupying load\n%s", ev.Kind, tr)
			}
			busy = ""
		}
	}
	if busy != "" {
		t.Fatalf("channel left busy at end of trace\n%s", tr)
	}
	if !reflect.DeepEqual(tr.CacheAtEnter["leaf"], []string{"A", "B"}) {
		t.Fatalf("leaf entry cache = %v, want [A B]", tr.CacheAtEnter["leaf"])
	}
	assertTraceInvariants(t, tr, 2, tree)
}

// TestChildContinueBeatsCancel: with one beat already sunk on a slow useful
// expert, continuing beats restarting a short fresh one.
func TestChildContinueBeatsCancel(t *testing.T) {
	tree := &Tree{
		Experts: []ExpertSpec{
			{ID: "A", LoadBeats: 1},
			{ID: "B", LoadBeats: 6},
			{ID: "C", LoadBeats: 4},
		},
		Nodes: []NodeSpec{
			{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 5, Children: []ChildSpec{
				{NodeID: "b", ProbNum: 1, ProbDen: 2},
				{NodeID: "c", ProbNum: 1, ProbDen: 2},
			}},
			{ID: "b", ExpertIDs: []string{"B"}, ComputeBeats: 1},
			{ID: "c", ExpertIDs: []string{"C"}, ComputeBeats: 1},
		},
		RootID:     "root",
		CacheSlots: 3,
	}
	p, err := Solve(tree)
	if err != nil {
		t.Fatal(err)
	}
	// A: 1 wait beat. Compute starts B; at announcement B has 1 beat left.
	// b: continue -> 1 wait beat. c: cancel B, load C -> 4 wait beats.
	assertRat(t, "expected", p.ExpectedWaiting(), ratNum(7, 2))
	trB, err := p.Replay([]string{"root", "b"})
	if err != nil {
		t.Fatal(err)
	}
	if trB.TotalWaitingBeats != 2 || countEvents(trB, EventLoadCancel) != 0 {
		t.Fatalf("branch b should continue B (wait 2)\n%s", trB)
	}
	trC, err := p.Replay([]string{"root", "c"})
	if err != nil {
		t.Fatal(err)
	}
	if trC.TotalWaitingBeats != 5 || countEvents(trC, EventLoadCancel) != 1 {
		t.Fatalf("branch c should cancel B and load C (wait 5)\n%s", trC)
	}
	assertTraceInvariants(t, trB, 3, tree)
	assertTraceInvariants(t, trC, 3, tree)
}

// TestChildCancelBeatsContinue: when the remaining load on the inherited expert
// is long and the alternative is short, cancelling is optimal.
func TestChildCancelBeatsContinue(t *testing.T) {
	tree := &Tree{
		Experts: []ExpertSpec{
			{ID: "A", LoadBeats: 1},
			{ID: "B", LoadBeats: 10},
			{ID: "C", LoadBeats: 2},
		},
		Nodes: []NodeSpec{
			{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 2, Children: []ChildSpec{
				{NodeID: "b", ProbNum: 1, ProbDen: 2},
				{NodeID: "c", ProbNum: 1, ProbDen: 2},
			}},
			{ID: "b", ExpertIDs: []string{"B"}, ComputeBeats: 1},
			{ID: "c", ExpertIDs: []string{"C"}, ComputeBeats: 1},
		},
		RootID:     "root",
		CacheSlots: 3,
	}
	p, err := Solve(tree)
	if err != nil {
		t.Fatal(err)
	}
	// A: 1. At announcement B has 8 beats left. b: continue = 8. c: cancel,
	// load C = 2. Expectation = 1 + (8+2)/2 = 6.
	assertRat(t, "expected", p.ExpectedWaiting(), ratNum(6, 1))
	trB, err := p.Replay([]string{"root", "b"})
	if err != nil {
		t.Fatal(err)
	}
	if trB.TotalWaitingBeats != 9 {
		t.Fatalf("branch b wait = %d want 9\n%s", trB.TotalWaitingBeats, trB)
	}
	trC, err := p.Replay([]string{"root", "c"})
	if err != nil {
		t.Fatal(err)
	}
	if trC.TotalWaitingBeats != 3 {
		t.Fatalf("branch c wait = %d want 3\n%s", trC.TotalWaitingBeats, trC)
	}
	if countEvents(trC, EventLoadCancel) != 1 {
		t.Fatalf("branch c must cancel B\n%s", trC)
	}
	assertTraceInvariants(t, trB, 3, tree)
	assertTraceInvariants(t, trC, 3, tree)
}

// TestReplayWeightedIdentity: enumerate every root-to-leaf path and verify that
// the probability-weighted replay waits equal the DP expectation exactly.
func TestReplayWeightedIdentity(t *testing.T) {
	tree := &Tree{
		Experts: []ExpertSpec{
			{ID: "A", LoadBeats: 3},
			{ID: "B", LoadBeats: 5},
			{ID: "C", LoadBeats: 4},
			{ID: "D", LoadBeats: 2},
		},
		Nodes: []NodeSpec{
			{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 4, Children: []ChildSpec{
				{NodeID: "mid", ProbNum: 2, ProbDen: 3},
				{NodeID: "d", ProbNum: 1, ProbDen: 3},
			}},
			{ID: "mid", ExpertIDs: []string{"B"}, ComputeBeats: 2, Children: []ChildSpec{
				{NodeID: "b1", ProbNum: 1, ProbDen: 4},
				{NodeID: "b2", ProbNum: 3, ProbDen: 4},
			}},
			{ID: "b1", ExpertIDs: []string{"C"}, ComputeBeats: 1},
			{ID: "b2", ExpertIDs: []string{"D"}, ComputeBeats: 1},
			{ID: "d", ExpertIDs: []string{"D"}, ComputeBeats: 1},
		},
		RootID:     "root",
		CacheSlots: 3,
	}
	p, err := Solve(tree)
	if err != nil {
		t.Fatal(err)
	}

	type leafPath struct {
		path []string
		prob *big.Rat
	}
	paths := []leafPath{
		{[]string{"root", "mid", "b1"}, ratNum(2, 3).Mul(ratNum(2, 3), ratNum(1, 4))},
		{[]string{"root", "mid", "b2"}, ratNum(2, 3).Mul(ratNum(2, 3), ratNum(3, 4))},
		{[]string{"root", "d"}, ratNum(1, 3)},
	}
	weighted := new(big.Rat)
	for _, lp := range paths {
		tr, err := p.Replay(lp.path)
		if err != nil {
			t.Fatal(err)
		}
		assertTraceInvariants(t, tr, 3, tree)
		weighted.Add(weighted,
			new(big.Rat).Mul(lp.prob, big.NewRat(int64(tr.TotalWaitingBeats), 1)))
	}
	assertRat(t, "weighted replay vs DP", weighted, p.ExpectedWaiting())
}

// TestBoundaryLoads: one-beat loads, zero-compute leaves, pre-cached roots and
// completion exactly at the announcement boundary.
func TestBoundaryLoads(t *testing.T) {
	t.Run("one-beat load completes in one wait beat", func(t *testing.T) {
		tree := &Tree{
			Experts: []ExpertSpec{{ID: "A", LoadBeats: 1}},
			Nodes:   []NodeSpec{{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 0}},
			RootID:  "root", CacheSlots: 1,
		}
		p, err := Solve(tree)
		if err != nil {
			t.Fatal(err)
		}
		assertRat(t, "expect", p.ExpectedWaiting(), ratNum(1, 1))
		tr, err := p.Replay([]string{"root"})
		if err != nil {
			t.Fatal(err)
		}
		if countEvents(tr, EventLoadStart) != 1 || countEvents(tr, EventLoadComplete) != 1 {
			t.Fatalf("single one-beat load events wrong\n%s", tr)
		}
		assertTraceInvariants(t, tr, 1, tree)
	})

	t.Run("pre-cached root waits zero", func(t *testing.T) {
		tree := &Tree{
			Experts: []ExpertSpec{{ID: "A", LoadBeats: 4}},
			Nodes:   []NodeSpec{{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 2}},
			RootID:  "root", CacheSlots: 1, InitialCache: []string{"A"},
		}
		p, err := Solve(tree)
		if err != nil {
			t.Fatal(err)
		}
		assertRat(t, "expect", p.ExpectedWaiting(), ratNum(0, 1))
		tr, err := p.Replay([]string{"root"})
		if err != nil {
			t.Fatal(err)
		}
		if tr.TotalWaitingBeats != 0 || countEvents(tr, EventWaitBeat) != 0 {
			t.Fatalf("pre-cached root should not wait\n%s", tr)
		}
		assertTraceInvariants(t, tr, 1, tree)
	})

	t.Run("load completes exactly at announcement", func(t *testing.T) {
		tree := &Tree{
			Experts: []ExpertSpec{
				{ID: "A", LoadBeats: 2},
				{ID: "B", LoadBeats: 3},
			},
			Nodes: []NodeSpec{
				{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 3, Children: []ChildSpec{
					{NodeID: "leaf", ProbNum: 1, ProbDen: 1},
				}},
				{ID: "leaf", ExpertIDs: []string{"B"}, ComputeBeats: 0},
			},
			RootID: "root", CacheSlots: 2,
		}
		p, err := Solve(tree)
		if err != nil {
			t.Fatal(err)
		}
		// A costs 2 wait beats; B's 3-beat load fits exactly in the compute
		// window, so the leaf waits zero.
		assertRat(t, "expect", p.ExpectedWaiting(), ratNum(2, 1))
		tr, err := p.Replay([]string{"root", "leaf"})
		if err != nil {
			t.Fatal(err)
		}
		ann, ok := findEvent(tr, EventAnnounce, "")
		if !ok || !contains(ann.Cache, "B") {
			t.Fatalf("B must be resident exactly at announcement\n%s", tr)
		}
		assertTraceInvariants(t, tr, 2, tree)
	})
}

// TestSixExpertCapacity: the supported maximum of six experts with a branching
// tree is solved and every leaf path replays cleanly.
func TestSixExpertCapacity(t *testing.T) {
	tree := &Tree{
		Experts: []ExpertSpec{
			{ID: "A", LoadBeats: 2},
			{ID: "B", LoadBeats: 3},
			{ID: "C", LoadBeats: 4},
			{ID: "D", LoadBeats: 5},
			{ID: "E", LoadBeats: 2},
			{ID: "F", LoadBeats: 1},
		},
		Nodes: []NodeSpec{
			{ID: "root", ExpertIDs: []string{"A", "B"}, ComputeBeats: 4, Children: []ChildSpec{
				{NodeID: "l", ProbNum: 1, ProbDen: 2},
				{NodeID: "r", ProbNum: 1, ProbDen: 2},
			}},
			{ID: "l", ExpertIDs: []string{"C", "D"}, ComputeBeats: 2},
			{ID: "r", ExpertIDs: []string{"E", "F"}, ComputeBeats: 2},
		},
		RootID: "root", CacheSlots: 4,
	}
	p, err := Solve(tree)
	if err != nil {
		t.Fatal(err)
	}
	if p.ExpectedWaiting().Sign() < 0 {
		t.Fatal("negative expectation")
	}
	for _, path := range [][]string{{"root", "l"}, {"root", "r"}} {
		tr, err := p.Replay(path)
		if err != nil {
			t.Fatal(err)
		}
		assertTraceInvariants(t, tr, 4, tree)
	}
}

// TestValidationErrors exercises the required input guards.
func TestValidationErrors(t *testing.T) {
	base := func() *Tree {
		return &Tree{
			Experts: []ExpertSpec{{ID: "A", LoadBeats: 2}, {ID: "B", LoadBeats: 3}},
			Nodes: []NodeSpec{
				{ID: "root", ExpertIDs: []string{"A"}, ComputeBeats: 1, Children: []ChildSpec{
					{NodeID: "leaf", ProbNum: 1, ProbDen: 1},
				}},
				{ID: "leaf", ExpertIDs: []string{"B"}, ComputeBeats: 1},
			},
			RootID: "root", CacheSlots: 2,
		}
	}
	t.Run("too many experts", func(t *testing.T) {
		tr := base()
		tr.Experts = append(tr.Experts,
			ExpertSpec{ID: "C", LoadBeats: 1}, ExpertSpec{ID: "D", LoadBeats: 1},
			ExpertSpec{ID: "E", LoadBeats: 1}, ExpertSpec{ID: "F", LoadBeats: 1},
			ExpertSpec{ID: "G", LoadBeats: 1})
		if _, err := Solve(tr); err == nil {
			t.Fatal("expected >6 expert error")
		}
	})
	t.Run("non-positive load", func(t *testing.T) {
		tr := base()
		tr.Experts[0].LoadBeats = 0
		if _, err := Solve(tr); err == nil {
			t.Fatal("expected load-beats error")
		}
	})
	t.Run("unknown expert reference", func(t *testing.T) {
		tr := base()
		tr.Nodes[0].ExpertIDs = []string{"Z"}
		if _, err := Solve(tr); err == nil {
			t.Fatal("expected unknown expert error")
		}
	})
	t.Run("probabilities do not sum to one", func(t *testing.T) {
		tr := base()
		tr.Nodes[0].Children[0].ProbNum = 2
		if _, err := Solve(tr); err == nil {
			t.Fatal("expected probability sum error")
		}
	})
	t.Run("cache smaller than required set", func(t *testing.T) {
		tr := base()
		tr.CacheSlots = 1
		tr.Nodes[1].ExpertIDs = []string{"A", "B"}
		if _, err := Solve(tr); err == nil {
			t.Fatal("expected cache geometry error")
		}
	})
	t.Run("duplicate node id", func(t *testing.T) {
		tr := base()
		tr.Nodes[1].ID = "root"
		if _, err := Solve(tr); err == nil {
			t.Fatal("expected duplicate node error")
		}
	})
	t.Run("cycle is rejected", func(t *testing.T) {
		tr := base()
		tr.Nodes[1].Children = []ChildSpec{{NodeID: "root", ProbNum: 1, ProbDen: 1}}
		if _, err := Solve(tr); err == nil {
			t.Fatal("expected tree/cycle error")
		}
	})
	t.Run("bad replay path", func(t *testing.T) {
		p, err := Solve(base())
		if err != nil {
			t.Fatal(err)
		}
		if _, err := p.Replay([]string{"leaf"}); err == nil {
			t.Fatal("expected non-root path error")
		}
		if _, err := p.Replay(nil); err == nil {
			t.Fatal("expected empty path error")
		}
		if _, err := p.Replay([]string{"root", "root"}); err == nil {
			t.Fatal("expected non-child path error")
		}
	})
}
