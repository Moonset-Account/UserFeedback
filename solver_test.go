package framesched_test

import (
	"strings"
	"testing"

	"framesched"
)

// TestSingleStationGuardCyclic is the minimal normal scenario: one station,
// one U and one D quota, guard length 1. The proven lower bound
// 1+1+2*1 = 4 is attainable by U I D I, where both U->D and D->U changes
// (the latter crossing the frame wrap) have exactly one idle guard slot.
func TestSingleStationGuardCyclic(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{{
			ID: "S1", MinUplink: 1, MinDownlink: 1,
			GuardSlots: 1, MaxServiceGap: 6,
		}},
		MaxFrameLen: 8,
	}
	sol, err := framesched.Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	assertValid(t, p, sol)
	if sol.FrameLen != 4 {
		t.Fatalf("FrameLen = %d, want 4", sol.FrameLen)
	}
	assertGridExact(t, sol, []string{"UIDI"})
	ss := sol.ByID["S1"]
	if ss.MaxServiceGap != 2 || ss.MaxIdleRun != 1 {
		t.Fatalf("stats = gap %d idle %d, want gap 2 idle 1", ss.MaxServiceGap, ss.MaxIdleRun)
	}
	if ss.CountUplink != 1 || ss.CountDownlink != 1 || ss.CountIdle != 2 {
		t.Fatalf("counts = U%d D%d I%d", ss.CountUplink, ss.CountDownlink, ss.CountIdle)
	}
	assertShortest(t, p, sol)

	// Public accessor and rendered grid.
	if d, ok := sol.DirectionAt("S1", 2); !ok || d != framesched.Downlink {
		t.Fatalf("DirectionAt(S1,2) = %v,%v want D,true", d, ok)
	}
	grid := sol.Grid()
	if len(grid) != 1 || len(grid[0]) != 4 || grid[0][0] != framesched.Uplink {
		t.Fatalf("Grid() malformed: %v", grid)
	}
	text := sol.String()
	for _, want := range []string{"frame length: 4", "S1:", "U I D I", "maxServiceGap=2"} {
		if !strings.Contains(text, want) {
			t.Fatalf("String() missing %q:\n%s", want, text)
		}
	}
}

// TestAnchorPinsAbsoluteSlot checks that the producer's synchronization
// anchor is honoured at the exact absolute index and that an anchor beyond
// the guard lower bound raises the shortest period.
func TestAnchorPinsAbsoluteSlot(t *testing.T) {
	// Anchor at slot 2 = D: the L=4 canonical pattern U I D I already lands
	// D on slot 2, so the shortest period stays 4 but the phase is pinned.
	p := framesched.Problem{
		Stations: []framesched.StationSpec{{
			ID: "S1", MinUplink: 1, MinDownlink: 1,
			GuardSlots: 1, MaxServiceGap: 6,
			Anchor: &framesched.Anchor{StationID: "S1", Slot: 2, Dir: framesched.Downlink},
		}},
		MaxFrameLen: 8,
	}
	sol, err := framesched.Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	assertValid(t, p, sol)
	if sol.FrameLen != 4 {
		t.Fatalf("FrameLen = %d, want 4", sol.FrameLen)
	}
	if got := mustDir(t, sol, "S1", 2); got != framesched.Downlink {
		t.Fatalf("anchor slot 2 = %s, want D", got)
	}
	assertGridExact(t, sol, []string{"UIDI"})
	assertShortest(t, p, sol)

	// Anchor at slot 5 = U forces L >= 6 (slot index + 1), above the guard
	// lower bound 4. The returned L=6 pattern must keep U at slot 5.
	p2 := framesched.Problem{
		Stations: []framesched.StationSpec{{
			ID: "S1", MinUplink: 1, MinDownlink: 1,
			GuardSlots: 1, MaxServiceGap: 8,
			Anchor: &framesched.Anchor{StationID: "S1", Slot: 5, Dir: framesched.Uplink},
		}},
		MaxFrameLen: 10,
	}
	sol2, err := framesched.Solve(p2)
	if err != nil {
		t.Fatalf("Solve p2: %v", err)
	}
	assertValid(t, p2, sol2)
	if sol2.FrameLen != 6 {
		t.Fatalf("FrameLen = %d, want 6 (anchor slot 5 needs L>=6)", sol2.FrameLen)
	}
	if got := mustDir(t, sol2, "S1", 5); got != framesched.Uplink {
		t.Fatalf("anchor slot 5 = %s, want U", got)
	}
	assertShortest(t, p2, sol2)
}

// TestAdjacencyAndInterleaving is the headline interleaving case from the
// statement: adjacent A/B must never be opposite in the same slot; A is
// anchored to U at slot 0 and has no guard, B needs a guard at every
// change. At L=4 the unique compatible alignment is
//
//	A = U U U D   (anchor U@0; A's D only at slot 3)
//	B = I U I D   (guard gaps U@1->D@3 and wrap D@3->U@1 each have 1 idle)
//
// In particular B's D at slot 3 matches A's D (not opposite), and B's
// wrap-around guard crosses the frame boundary correctly.
func TestAdjacencyAndInterleaving(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{
			{
				ID: "A", MinUplink: 1, MinDownlink: 1,
				GuardSlots: 0, MaxServiceGap: 8,
				Anchor: &framesched.Anchor{StationID: "A", Slot: 0, Dir: framesched.Uplink},
			},
			{
				ID: "B", MinUplink: 1, MinDownlink: 1,
				GuardSlots: 1, MaxServiceGap: 6,
			},
		},
		Edges:       []framesched.Edge{{A: "A", B: "B"}},
		MaxFrameLen: 8,
	}
	sol, err := framesched.Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v\n", err)
	}
	assertValid(t, p, sol)
	if sol.FrameLen != 4 {
		t.Fatalf("FrameLen = %d, want 4", sol.FrameLen)
	}
	assertGridExact(t, sol, []string{"UUUD", "IUID"})

	a := sol.ByID["A"]
	b := sol.ByID["B"]
	if a.MaxServiceGap != 1 || a.MaxIdleRun != 0 {
		t.Fatalf("A stats gap=%d idle=%d want 1/0", a.MaxServiceGap, a.MaxIdleRun)
	}
	if b.MaxServiceGap != 2 || b.MaxIdleRun != 1 {
		t.Fatalf("B stats gap=%d idle=%d want 2/1", b.MaxServiceGap, b.MaxIdleRun)
	}
	// Explicit cyclic guard re-check for B across the wrap.
	if b.Dir[3] != framesched.Downlink || b.Dir[1] != framesched.Uplink || b.Dir[0] != framesched.Idle {
		t.Fatalf("B layout unexpected: %v", b.Dir)
	}
	assertShortest(t, p, sol)

	// The same instance expressed through the classic adjacency-map API,
	// with an asymmetric listing that must be canonicalized/deduplicated.
	pm := framesched.NewProblem(
		[]framesched.StationSpec{p.Stations[0], p.Stations[1]},
		map[string][]string{"A": {"B"}, "B": {"A", "A"}},
		8,
	)
	if len(pm.Edges) != 1 || pm.Edges[0] != (framesched.Edge{A: "A", B: "B"}) {
		t.Fatalf("NewProblem edges = %+v, want single canonical A-B", pm.Edges)
	}
	solm, err := framesched.Solve(pm)
	if err != nil {
		t.Fatalf("Solve via adjacency map: %v", err)
	}
	assertValid(t, pm, solm)
	assertGridExact(t, solm, []string{"UUUD", "IUID"})
}

// TestQuotaExactPeriod verifies quota-driven shortest length and deterministic
// first pattern when the quota sum exactly fills the frame.
func TestQuotaExactPeriod(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{{
			ID: "Q", MinUplink: 2, MinDownlink: 1,
			GuardSlots: 0, MaxServiceGap: 3,
		}},
		MaxFrameLen: 10,
	}
	sol, err := framesched.Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	assertValid(t, p, sol)
	if sol.FrameLen != 3 {
		t.Fatalf("FrameLen = %d, want 3", sol.FrameLen)
	}
	assertGridExact(t, sol, []string{"UUD"})
	assertShortest(t, p, sol)
}

// TestTightLengthRejectedThenLongerSucceeds is the boundary/interleaving
// case where the proven lower bound L=3 is individually feasible for both
// stations but jointly impossible across the edge: at L=3 the quota sums
// fill every slot, so A is forced to a word with one U/two D while B is
// forced to two U/one D; adjacency forbids opposite directions and no idle
// slot exists to relax the mismatch. At L=4 the extra slot lets both use
// UUDD, satisfying both quotas and the edge. The public length loop must
// record both tried lengths and return 4.
func TestTightLengthRejectedThenLongerSucceeds(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{
			{ID: "A", MinUplink: 1, MinDownlink: 2, GuardSlots: 0, MaxServiceGap: 8},
			{ID: "B", MinUplink: 2, MinDownlink: 1, GuardSlots: 0, MaxServiceGap: 8},
		},
		Edges:       []framesched.Edge{{A: "A", B: "B"}},
		MaxFrameLen: 6,
	}
	sol, err := framesched.Solve(p)
	if err != nil {
		t.Fatalf("Solve: %v", err)
	}
	assertValid(t, p, sol)
	if sol.FrameLen != 4 {
		t.Fatalf("FrameLen = %d, want 4", sol.FrameLen)
	}
	wantTried := []int{3, 4}
	if len(sol.LengthsTried) != len(wantTried) {
		t.Fatalf("LengthsTried = %v, want %v", sol.LengthsTried, wantTried)
	}
	for i := range wantTried {
		if sol.LengthsTried[i] != wantTried[i] {
			t.Fatalf("LengthsTried = %v, want %v", sol.LengthsTried, wantTried)
		}
	}
	assertGridExact(t, sol, []string{"UUDD", "UUDD"})

	// Black-box minimality: cap 3 must be infeasible.
	short := p
	short.MaxFrameLen = 3
	if _, err := framesched.Solve(short); err == nil {
		t.Fatal("cap=3 should be infeasible due to the quota/adjacency clash")
	}
}

// TestDeterminism solves the same interleaving problem twice and requires
// byte-identical grids and length traces.
func TestDeterminism(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{
			{ID: "A", MinUplink: 1, MinDownlink: 2, GuardSlots: 1, MaxServiceGap: 6,
				Anchor: &framesched.Anchor{StationID: "A", Slot: 1, Dir: framesched.Downlink}},
			{ID: "B", MinUplink: 2, MinDownlink: 2, GuardSlots: 0, MaxServiceGap: 5},
			{ID: "C", MinUplink: 1, MinDownlink: 1, GuardSlots: 2, MaxServiceGap: 9},
		},
		Edges:       []framesched.Edge{{A: "A", B: "B"}, {A: "B", B: "C"}, {A: "A", B: "C"}},
		MaxFrameLen: 12,
	}
	s1, err := framesched.Solve(p)
	if err != nil {
		t.Fatalf("Solve #1: %v", err)
	}
	s2, err := framesched.Solve(p)
	if err != nil {
		t.Fatalf("Solve #2: %v", err)
	}
	if s1.FrameLen != s2.FrameLen {
		t.Fatalf("FrameLen nondeterministic: %d vs %d", s1.FrameLen, s2.FrameLen)
	}
	if g1, g2 := gridOf(s1), gridOf(s2); !equalStrings(g1, g2) {
		t.Fatalf("grids nondeterministic:\n%v\n%v", g1, g2)
	}
	if !equalInts(s1.LengthsTried, s2.LengthsTried) {
		t.Fatalf("LengthsTried nondeterministic: %v vs %v", s1.LengthsTried, s2.LengthsTried)
	}
	assertValid(t, p, s1)
}

func mustDir(t *testing.T, sol *framesched.Solution, id string, slot int) framesched.Direction {
	t.Helper()
	d, ok := sol.DirectionAt(id, slot)
	if !ok {
		t.Fatalf("no station %s", id)
	}
	return d
}

func equalStrings(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func equalInts(a, b []int) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}
