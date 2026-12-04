package isolation_test

import (
	"math/big"
	"testing"

	"lineisolation/isolation"
)

// TestSyntheticAcceptanceMatrix verifies the full narrative on the local
// synthetic acceptance matrix: three DAG states (two routes plus the
// switch-over coexistence), three bands, four shared binary components,
// exact opposite-polarity cancellation, worst-case over-limit status with
// exact excess, and the unique matrix-wide attainable common gear combo.
func TestSyntheticAcceptanceMatrix(t *testing.T) {
	m := isolation.SyntheticAcceptanceMatrix()
	if err := m.Validate(); err != nil {
		t.Fatalf("synthetic matrix must validate: %v", err)
	}
	rep, err := isolation.Assess(m)
	if err != nil {
		t.Fatalf("Assess: %v", err)
	}

	// Four two-gear components => 16 enumerated combinations per topology.
	for _, rr := range rep.Routes {
		if rr.AssignmentCount != 16 {
			t.Errorf("route %s assignment count = %d, want 16", rr.TopologyID, rr.AssignmentCount)
		}
	}
	if len(rep.ComponentOrder) != 4 {
		t.Fatalf("component order len = %d", len(rep.ComponentOrder))
	}

	// The acceptance deliverable: exactly one matrix-wide common combo,
	// enumeration counter 8 (C_SW=1, all others 0).
	wantWitness := isolation.SyntheticExpectedGlobalWitness()
	if !rep.HasGlobalWitness {
		t.Fatal("expected a matrix-wide global witness")
	}
	if !assignmentsEqual(rep.GlobalWitness, wantWitness) {
		t.Fatalf("global witness = %s (counter %d), want %s (counter 8)",
			isolation.FormatAssignment(rep.ComponentOrder, rep.GlobalWitness),
			assignmentCounter(rep.GlobalWitness, rep.ComponentOrder),
			isolation.FormatAssignment(rep.ComponentOrder, wantWitness))
	}
	if got := assignmentCounter(rep.GlobalWitness, rep.ComponentOrder); got != 8 {
		t.Fatalf("global witness counter = %d, want 8", got)
	}
	if len(rep.GlobalFeasible) != 1 {
		t.Fatalf("global feasible combos = %d, want exactly 1: %v", len(rep.GlobalFeasible), rep.GlobalFeasible)
	}
	if rep.GlobalVerdict() != isolation.VerdictConditional {
		t.Fatalf("global verdict = %s, want RELEASED_WITH_GEARS", rep.GlobalVerdict())
	}

	routeA := rep.FindRoute(isolation.TopoRouteA)
	routeB := rep.FindRoute(isolation.TopoRouteB)
	switchT := rep.FindRoute(isolation.TopoSwitchOver)
	if routeA == nil || routeB == nil || switchT == nil {
		t.Fatalf("missing route reports: A=%v B=%v SW=%v", routeA, routeB, switchT)
	}
	if routeA.Verdict() != isolation.VerdictConditional ||
		routeB.Verdict() != isolation.VerdictConditional ||
		switchT.Verdict() != isolation.VerdictConditional {
		t.Fatalf("verdicts A=%s B=%s SW=%s, want all CONDITIONAL",
			routeA.Verdict(), routeB.Verdict(), switchT.Verdict())
	}
	if len(rep.ReleasableRoutes) != 3 {
		t.Fatalf("releasable routes = %v, want all 3", rep.ReleasableRoutes)
	}
	if len(rep.BlockedRoutes) != 0 {
		t.Fatalf("blocked routes = %v, want none", rep.BlockedRoutes)
	}
	if len(rep.ConditionalRoutes) != 3 {
		t.Fatalf("conditional routes = %v, want all 3", rep.ConditionalRoutes)
	}

	// Route A's own first witness is the all-zero combo (counter 0), where
	// its EXT_A mid/low paths cancel exactly.
	allZero := isolation.SyntheticAllZeroAssignment()
	if !assignmentsEqual(routeA.Witness, allZero) {
		t.Fatalf("Route A witness = %s, want all-zero",
			isolation.FormatAssignment(rep.ComponentOrder, routeA.Witness))
	}

	// ---- Anchor: switch-over transient EXT_C worst-case status ----
	swCmid := switchT.FindCell(isolation.PortExtC, isolation.BandMid)
	ratMustString(t, swCmid.WorstAbsolute, "3/10")
	ratMustString(t, swCmid.WorstSigned, "3/10")
	ratMustString(t, swCmid.Limit, "1/10")
	ratMustString(t, swCmid.WorstExcess, "1/5")
	if !assignmentsEqual(swCmid.WorstAssignment, allZero) {
		t.Fatalf("SW EXT_C mid worst assignment = %s, want all-zero",
			isolation.FormatAssignment(rep.ComponentOrder, swCmid.WorstAssignment))
	}
	swChigh := switchT.FindCell(isolation.PortExtC, isolation.BandHigh)
	ratMustString(t, swChigh.WorstAbsolute, "11/80")
	ratMustString(t, swChigh.WorstExcess, "3/80")

	// ---- Anchor: Route A EXT_A worst at counter 1 (C_BAL=1, C_PHASE=0) ----
	aAmid := routeA.FindCell(isolation.PortExtA, isolation.BandMid)
	ratMustString(t, aAmid.WorstAbsolute, "1/4")
	ratMustString(t, aAmid.WorstSigned, "1/4")
	ratMustString(t, aAmid.WorstExcess, "3/20")
	wantCounter1 := isolation.Assignment{
		isolation.CompBalance: isolation.Gear1,
		isolation.CompPhase:   isolation.Gear0,
		isolation.CompTap:     isolation.Gear0,
		isolation.CompSwitch:  isolation.Gear0,
	}
	if !assignmentsEqual(aAmid.WorstAssignment, wantCounter1) {
		t.Fatalf("Route A EXT_A mid worst assignment = %s",
			isolation.FormatAssignment(rep.ComponentOrder, aAmid.WorstAssignment))
	}
	aAhigh := routeA.FindCell(isolation.PortExtA, isolation.BandHigh)
	ratMustString(t, aAhigh.WorstAbsolute, "1/8")
	ratMustString(t, aAhigh.WorstSigned, "-1/8")
	ratMustString(t, aAhigh.WorstExcess, "1/40")

	// ---- Anchor: Route B EXT_A mid worst 3/10 at counter 1 ----
	bAmid := routeB.FindCell(isolation.PortExtA, isolation.BandMid)
	ratMustString(t, bAmid.WorstAbsolute, "3/10")
	ratMustString(t, bAmid.WorstExcess, "1/5")
	// At the all-zero combo Route B EXT_A mid equals the 1/10 ceiling exactly
	// (inclusive boundary), verified through the independent DP entry point.
	valsB, err := isolation.EvaluateTopology(m, isolation.TopoRouteB, isolation.BandMid, allZero)
	if err != nil {
		t.Fatal(err)
	}
	ratMustString(t, valsB[isolation.PortExtA], "1/10")

	// ---- Anchor: worst EXT_B status in switch is 3/5 at counter 5 ----
	swBmid := switchT.FindCell(isolation.PortExtB, isolation.BandMid)
	ratMustString(t, swBmid.WorstAbsolute, "3/5")
	ratMustString(t, swBmid.WorstSigned, "-3/5")
	ratMustString(t, swBmid.Limit, "3/40")
	ratMustString(t, swBmid.WorstExcess, "21/40")
	wantCounter5 := isolation.Assignment{
		isolation.CompBalance: isolation.Gear1,
		isolation.CompPhase:   isolation.Gear0,
		isolation.CompTap:     isolation.Gear1,
		isolation.CompSwitch:  isolation.Gear0,
	}
	if !assignmentsEqual(swBmid.WorstAssignment, wantCounter5) {
		t.Fatalf("SW EXT_B mid worst assignment = %s",
			isolation.FormatAssignment(rep.ComponentOrder, swBmid.WorstAssignment))
	}

	// ---- Exact total violation count: A=6, B=4, SW=9 ----
	if len(rep.Violations) != 19 {
		t.Fatalf("total violations = %d, want 19", len(rep.Violations))
	}
	wantPerRoute := map[isolation.TopologyID]int{
		isolation.TopoRouteA:     6,
		isolation.TopoRouteB:     4,
		isolation.TopoSwitchOver: 9,
	}
	for _, rr := range rep.Routes {
		if len(rr.Violations) != wantPerRoute[rr.TopologyID] {
			t.Errorf("route %s violations = %d, want %d", rr.TopologyID, len(rr.Violations), wantPerRoute[rr.TopologyID])
		}
	}
	for _, v := range rep.Violations {
		if v.Excess == nil || v.Excess.Sign() <= 0 {
			t.Errorf("violation %s/%s/%s has non-positive excess", v.Topology, v.Port, v.Band)
		}
		if v.WorstAbsolute.Cmp(v.Limit) <= 0 {
			t.Errorf("violation %s/%s/%s worst %s must be strictly over limit %s",
				v.Topology, v.Port, v.Band, v.WorstAbsolute, v.Limit)
		}
		// The reported offending assignment must itself reproduce the worst
		// signed value when re-evaluated.
		vals, verr := isolation.EvaluateTopology(m, v.Topology, v.Band, v.Assignment)
		if verr != nil {
			t.Fatal(verr)
		}
		got := vals[v.Port]
		if got.Cmp(v.WorstSigned) != 0 {
			t.Errorf("violation assignment re-eval for %s/%s/%s = %s, report worst signed %s",
				v.Topology, v.Port, v.Band, got.RatString(), v.WorstSigned.RatString())
		}
	}

	// ---- Cancellation evidence: Route A EXT_A mid at all-zero ----
	trA, err := isolation.TracePaths(m, isolation.TopoRouteA, isolation.PortExtA, isolation.BandMid, allZero)
	if err != nil {
		t.Fatal(err)
	}
	if len(trA.Paths) != 2 {
		t.Fatalf("Route A EXT_A mid paths = %d, want 2", len(trA.Paths))
	}
	ratMustString(t, trA.Paths[0].Gain, "1/4")
	ratMustString(t, trA.Paths[1].Gain, "-1/4")
	ratMustString(t, trA.Sum, "0")
	valsA, err := isolation.EvaluateTopology(m, isolation.TopoRouteA, isolation.BandMid, allZero)
	if err != nil {
		t.Fatal(err)
	}
	if valsA[isolation.PortExtA].Cmp(trA.Sum) != 0 {
		t.Fatalf("DP %s != path sum %s", valsA[isolation.PortExtA].RatString(), trA.Sum.RatString())
	}
	// The two paths must be the expected node chains.
	if len(trA.Paths[0].Nodes) != 4 ||
		trA.Paths[0].Nodes[0] != isolation.NodeConf ||
		trA.Paths[0].Nodes[3] != isolation.PortExtA {
		t.Fatalf("unexpected first path nodes: %v", trA.Paths[0].Nodes)
	}

	// ---- Switch EXT_C: at the global witness the high-band pair cancels ----
	trCHighW, err := isolation.TracePaths(m, isolation.TopoSwitchOver, isolation.PortExtC, isolation.BandHigh, wantWitness)
	if err != nil {
		t.Fatal(err)
	}
	if len(trCHighW.Paths) != 2 {
		t.Fatalf("SW EXT_C high paths = %d, want 2", len(trCHighW.Paths))
	}
	ratMustString(t, trCHighW.Sum, "0") // -1/80 (C_SW gear1) + 1/80 (M3 cross)
	trCMidW, err := isolation.TracePaths(m, isolation.TopoSwitchOver, isolation.PortExtC, isolation.BandMid, wantWitness)
	if err != nil {
		t.Fatal(err)
	}
	ratMustString(t, trCMidW.Sum, "1/40") // -1/40 + 1/20
	trC0, err := isolation.TracePaths(m, isolation.TopoSwitchOver, isolation.PortExtC, isolation.BandMid, allZero)
	if err != nil {
		t.Fatal(err)
	}
	ratMustString(t, trC0.Sum, "3/10") // 1/4 + 1/20 at C_SW=0

	// ---- Independently re-verify the global witness cell by cell via DP ----
	for _, topoID := range []isolation.TopologyID{isolation.TopoRouteA, isolation.TopoRouteB, isolation.TopoSwitchOver} {
		rr := rep.FindRoute(topoID)
		for _, b := range m.Bands {
			vals, err := isolation.EvaluateTopology(m, topoID, b, wantWitness)
			if err != nil {
				t.Fatal(err)
			}
			for _, p := range m.ExternalPorts {
				cell := rr.FindCell(p, b)
				if cell == nil || !cell.HasLimit {
					continue
				}
				x := vals[p]
				ax := absRat(x)
				if ax.Cmp(cell.Limit) > 0 {
					t.Errorf("global witness violates %s/%s/%s: |%s|=%s > limit %s",
						topoID, p, b, x.RatString(), ax.RatString(), cell.Limit.RatString())
				}
			}
		}
	}
}

func absRat(x *big.Rat) *big.Rat {
	if x == nil {
		return new(big.Rat)
	}
	return new(big.Rat).Abs(x)
}

// TestSyntheticAssessmentDeterministic ensures repeated assessments yield the
// same witness order and violation sequence (deterministic enumeration).
func TestSyntheticAssessmentDeterministic(t *testing.T) {
	m := isolation.SyntheticAcceptanceMatrix()
	r1, err := isolation.Assess(m)
	if err != nil {
		t.Fatal(err)
	}
	r2, err := isolation.Assess(m)
	if err != nil {
		t.Fatal(err)
	}
	s1 := isolation.FormatAssignment(r1.ComponentOrder, r1.GlobalWitness)
	s2 := isolation.FormatAssignment(r2.ComponentOrder, r2.GlobalWitness)
	if s1 != s2 {
		t.Fatalf("global witness nondeterministic: %s vs %s", s1, s2)
	}
	if len(r1.Violations) != len(r2.Violations) {
		t.Fatalf("violation count differs: %d vs %d", len(r1.Violations), len(r2.Violations))
	}
	for i := range r1.Violations {
		v1, v2 := r1.Violations[i], r2.Violations[i]
		if v1.Topology != v2.Topology || v1.Port != v2.Port || v1.Band != v2.Band ||
			v1.WorstAbsolute.RatString() != v2.WorstAbsolute.RatString() ||
			isolation.FormatAssignment(r1.ComponentOrder, v1.Assignment) !=
				isolation.FormatAssignment(r2.ComponentOrder, v2.Assignment) {
			t.Fatalf("violation %d differs between runs:\n%+v\n%+v", i, v1, v2)
		}
	}
}
