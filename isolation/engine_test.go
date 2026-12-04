package isolation_test

import (
	"errors"
	"fmt"
	"math/big"
	"testing"
	"time"

	"lineisolation/isolation"
)

const testBand isolation.Band = "b"

func gearTable(g0, g1 *big.Rat) map[isolation.Gear]map[isolation.Band]*big.Rat {
	return map[isolation.Gear]map[isolation.Band]*big.Rat{
		isolation.Gear0: {testBand: g0},
		isolation.Gear1: {testBand: g1},
	}
}

// buildChainMatrix builds n component-controlled edges in series from S to
// N(n-1), each with gear0 coefficient 1/2 and gear1 coefficient 1, followed by
// a fixed unit edge to port P. Every component is distinct.
func buildChainMatrix(n int, limit *big.Rat) *isolation.Matrix {
	m := &isolation.Matrix{
		Name:          fmt.Sprintf("chain-%d", n),
		Source:        "S",
		ExternalPorts: []isolation.PortID{"P"},
		Bands:         []isolation.Band{testBand},
	}
	prev := isolation.NodeID("S")
	for i := 0; i < n; i++ {
		cid := isolation.ComponentID(fmt.Sprintf("C%d", i))
		m.Components = append(m.Components, isolation.ComponentSpec{ID: cid})
		next := isolation.NodeID(fmt.Sprintf("N%d", i))
		m.Topologies = append(m.Topologies, isolation.Topology{
			ID: isolation.TopologyID("chain"),
			Edges: []isolation.Edge{{
				ID:        isolation.EdgeID(fmt.Sprintf("e%d", i)),
				From:      prev,
				To:        next,
				Component: cid,
				GearCoeff: gearTable(isolation.Q(1, 2), isolation.Q(1, 1)),
			}},
		})
		// Merge all per-step edges into one topology by rebuilding below.
		prev = next
	}
	// Rebuild as a single topology (the loop above appended one topology per
	// edge; replace with one DAG containing the whole chain).
	topo := isolation.Topology{ID: "chain"}
	prev = "S"
	for i := 0; i < n; i++ {
		cid := isolation.ComponentID(fmt.Sprintf("C%d", i))
		next := isolation.NodeID(fmt.Sprintf("N%d", i))
		topo.Edges = append(topo.Edges, isolation.Edge{
			ID:        isolation.EdgeID(fmt.Sprintf("e%d", i)),
			From:      prev,
			To:        next,
			Component: cid,
			GearCoeff: gearTable(isolation.Q(1, 2), isolation.Q(1, 1)),
		})
		prev = next
	}
	topo.Edges = append(topo.Edges, isolation.Edge{
		ID: "e-final", From: prev, To: "P",
		Coeff: map[isolation.Band]*big.Rat{testBand: isolation.QInt(1)},
	})
	m.Topologies = []isolation.Topology{topo}
	if limit != nil {
		m.Limits = []isolation.PortLimit{{Port: "P", Max: limit}}
	}
	return m
}

func TestQExactRational(t *testing.T) {
	ratMustString(t, isolation.Q(1, 2), "1/2")
	ratMustString(t, isolation.Q(-3, 4), "-3/4")
	ratMustString(t, isolation.Q(6, 2), "3")
	if isolation.Q(1, 3).Cmp(isolation.Q(2, 6)) != 0 {
		t.Fatal("equivalent rationals must compare equal")
	}
	defer func() {
		if r := recover(); r == nil {
			t.Fatal("Q with zero denominator must panic")
		}
	}()
	_ = isolation.Q(1, 0)
}

func TestEnumerateAssignmentsOrderAndCount(t *testing.T) {
	comps := []isolation.ComponentSpec{{ID: "A"}, {ID: "B"}}
	asgs, err := isolation.EnumerateAssignments(comps)
	if err != nil {
		t.Fatal(err)
	}
	if len(asgs) != 4 {
		t.Fatalf("count = %d, want 4", len(asgs))
	}
	want := []isolation.Assignment{
		{"A": isolation.Gear0, "B": isolation.Gear0},
		{"A": isolation.Gear1, "B": isolation.Gear0},
		{"A": isolation.Gear0, "B": isolation.Gear1},
		{"A": isolation.Gear1, "B": isolation.Gear1},
	}
	for i := range want {
		if !assignmentsEqual(asgs[i], want[i]) {
			t.Fatalf("assignment %d = %v, want %v", i, asgs[i], want[i])
		}
	}

	// Zero components -> exactly one empty combination.
	empty, err := isolation.EnumerateAssignments(nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(empty) != 1 || len(empty[0]) != 0 {
		t.Fatalf("zero-component enumeration = %#v", empty)
	}

	// Thirteen components exceed the supported bound.
	big := make([]isolation.ComponentSpec, 13)
	for i := range big {
		big[i] = isolation.ComponentSpec{ID: isolation.ComponentID(fmt.Sprintf("C%d", i))}
	}
	if _, err := isolation.EnumerateAssignments(big); !errors.Is(err, isolation.ErrTooManyComponents) {
		t.Fatalf("13 components error = %v, want ErrTooManyComponents", err)
	}
}

// TestSharedGearAcrossPathsAndBands verifies that one ComponentID drives
// coefficients on two distinct paths and in two bands from a single gear.
func TestSharedGearAcrossPathsAndBands(t *testing.T) {
	m := &isolation.Matrix{
		Name:          "shared-gear",
		Source:        "S",
		ExternalPorts: []isolation.PortID{"P"},
		Bands:         []isolation.Band{"low", "high"},
		Components:    []isolation.ComponentSpec{{ID: "C"}},
		Topologies: []isolation.Topology{{
			ID: "t",
			Edges: []isolation.Edge{
				{ID: "eX", From: "S", To: "X", Component: "C", GearCoeff: map[isolation.Gear]map[isolation.Band]*big.Rat{
					isolation.Gear0: {"low": isolation.Q(1, 2), "high": isolation.Q(1, 4)},
					isolation.Gear1: {"low": isolation.Q(1, 1), "high": isolation.Q(1, 2)},
				}},
				{ID: "eY", From: "S", To: "Y", Component: "C", GearCoeff: map[isolation.Gear]map[isolation.Band]*big.Rat{
					isolation.Gear0: {"low": isolation.Q(1, 3), "high": isolation.Q(1, 6)},
					isolation.Gear1: {"low": isolation.Q(2, 3), "high": isolation.Q(1, 3)},
				}},
				{ID: "eXP", From: "X", To: "P", Coeff: map[isolation.Band]*big.Rat{"low": isolation.QInt(1), "high": isolation.QInt(1)}},
				{ID: "eYP", From: "Y", To: "P", Coeff: map[isolation.Band]*big.Rat{"low": isolation.QInt(1), "high": isolation.QInt(1)}},
			},
		}},
	}

	g0 := isolation.Assignment{"C": isolation.Gear0}
	g1 := isolation.Assignment{"C": isolation.Gear1}

	v, err := isolation.EvaluateTopology(m, "t", "low", g0)
	if err != nil {
		t.Fatal(err)
	}
	ratMustString(t, v["P"], "5/6") // 1/2 + 1/3

	v, err = isolation.EvaluateTopology(m, "t", "low", g1)
	if err != nil {
		t.Fatal(err)
	}
	ratMustString(t, v["P"], "5/3") // 1 + 2/3

	v, err = isolation.EvaluateTopology(m, "t", "high", g0)
	if err != nil {
		t.Fatal(err)
	}
	ratMustString(t, v["P"], "5/12") // 1/4 + 1/6

	v, err = isolation.EvaluateTopology(m, "t", "high", g1)
	if err != nil {
		t.Fatal(err)
	}
	ratMustString(t, v["P"], "5/6") // 1/2 + 1/3
}

// TestCancellationWitnessAndViolation builds two parallel paths of opposite
// polarity; at gear 0 they cancel exactly (limit 0 => witness), at gear 1 the
// worst case is 1/4 and must be reported as a concrete violation.
func TestCancellationWitnessAndViolation(t *testing.T) {
	m := &isolation.Matrix{
		Name:          "cancellation",
		Source:        "S",
		ExternalPorts: []isolation.PortID{"P"},
		Bands:         []isolation.Band{testBand},
		Components:    []isolation.ComponentSpec{{ID: "C"}},
		Topologies: []isolation.Topology{{
			ID: "t",
			Edges: []isolation.Edge{
				{ID: "e-pos", From: "S", To: "P", Component: "C",
					GearCoeff: gearTable(isolation.Q(1, 4), isolation.Q(1, 2))},
				{ID: "e-neg", From: "S", To: "P",
					Coeff: map[isolation.Band]*big.Rat{testBand: isolation.Q(-1, 4)}},
			},
		}},
		Limits: []isolation.PortLimit{{Port: "P", Max: isolation.QInt(0)}},
	}

	rep, err := isolation.Assess(m)
	if err != nil {
		t.Fatal(err)
	}
	if !rep.HasGlobalWitness {
		t.Fatal("expected a cancellation witness at gear 0")
	}
	wantWitness := isolation.Assignment{"C": isolation.Gear0}
	if !assignmentsEqual(rep.GlobalWitness, wantWitness) {
		t.Fatalf("global witness = %v, want %v", rep.GlobalWitness, wantWitness)
	}
	if rep.GlobalVerdict() != isolation.VerdictConditional {
		t.Fatalf("global verdict = %s, want CONDITIONAL", rep.GlobalVerdict())
	}

	rr := rep.Routes[0]
	if rr.Verdict() != isolation.VerdictConditional {
		t.Fatalf("route verdict = %s, want CONDITIONAL", rr.Verdict())
	}
	if len(rr.Feasible) != 1 {
		t.Fatalf("feasible combos = %d, want 1", len(rr.Feasible))
	}
	cell := rr.FindCell("P", testBand)
	ratMustString(t, cell.WorstAbsolute, "1/4")
	ratMustString(t, cell.WorstSigned, "1/4") // first worst at counter 1 (C=1)
	ratMustString(t, cell.BestAbsolute, "0")
	if !assignmentsEqual(cell.WorstAssignment, isolation.Assignment{"C": isolation.Gear1}) {
		t.Fatalf("worst assignment = %v", cell.WorstAssignment)
	}
	if len(rr.Violations) != 1 {
		t.Fatalf("violations = %d, want 1", len(rr.Violations))
	}
	v := rr.Violations[0]
	ratMustString(t, v.Excess, "1/4")
	if !assignmentsEqual(v.Assignment, isolation.Assignment{"C": isolation.Gear1}) {
		t.Fatalf("violation assignment = %v", v.Assignment)
	}

	// Path-level evidence: two paths, +1/4 and -1/4, sum exactly zero; the
	// path sum must agree with the DP node gain.
	tr, err := isolation.TracePaths(m, "t", "P", testBand, wantWitness)
	if err != nil {
		t.Fatal(err)
	}
	if len(tr.Paths) != 2 {
		t.Fatalf("paths = %d, want 2", len(tr.Paths))
	}
	// Paths are emitted in deterministic EdgeID order: "e-neg" before "e-pos".
	gainSet := map[string]bool{}
	for _, p := range tr.Paths {
		gainSet[p.Gain.RatString()] = true
	}
	if !gainSet["1/4"] || !gainSet["-1/4"] {
		t.Fatalf("path gains = %v, want one +1/4 and one -1/4", gainSet)
	}
	ratMustString(t, tr.Sum, "0")
	vals, err := isolation.EvaluateTopology(m, "t", testBand, wantWitness)
	if err != nil {
		t.Fatal(err)
	}
	if vals["P"].Cmp(tr.Sum) != 0 {
		t.Fatalf("DP gain %s != path sum %s", vals["P"].RatString(), tr.Sum.RatString())
	}
}

// TestLimitInclusiveEqualityAndBlocked covers the <= boundary and the
// no-feasible-combination blocked state.
func TestLimitInclusiveEqualityAndBlocked(t *testing.T) {
	base := &isolation.Matrix{
		Name:          "boundary",
		Source:        "S",
		ExternalPorts: []isolation.PortID{"P"},
		Bands:         []isolation.Band{testBand},
		Topologies: []isolation.Topology{{
			ID: "t",
			Edges: []isolation.Edge{{
				ID: "e", From: "S", To: "P",
				Coeff: map[isolation.Band]*big.Rat{testBand: isolation.Q(1, 2)},
			}},
		}},
	}

	// Limit exactly equal to the gain: inclusive pass, robust release.
	eq := *base
	eq.Limits = []isolation.PortLimit{{Port: "P", Max: isolation.Q(1, 2)}}
	rep, err := isolation.Assess(&eq)
	if err != nil {
		t.Fatal(err)
	}
	rr := rep.Routes[0]
	if rr.Verdict() != isolation.VerdictRobust {
		t.Fatalf("equality limit verdict = %s, want ROBUST", rr.Verdict())
	}
	if len(rr.Violations) != 0 {
		t.Fatalf("equality must not violate, got %d", len(rr.Violations))
	}
	cell := rr.FindCell("P", testBand)
	if !cell.WorstBreaches {
		// explicit: 1/2 <= 1/2
	} else {
		t.Fatal("equal absolute gain and limit must pass")
	}

	// Tighter limit: the only (empty) combination cannot pass -> BLOCKED with
	// exact excess 1/4.
	tight := *base
	tight.Limits = []isolation.PortLimit{{Port: "P", Max: isolation.Q(1, 4)}}
	rep2, err := isolation.Assess(&tight)
	if err != nil {
		t.Fatal(err)
	}
	rr2 := rep2.Routes[0]
	if rr2.Verdict() != isolation.VerdictBlocked {
		t.Fatalf("tight limit verdict = %s, want BLOCKED", rr2.Verdict())
	}
	if rep2.HasGlobalWitness {
		t.Fatal("blocked matrix must not produce a global witness")
	}
	if rep2.GlobalVerdict() != isolation.VerdictBlocked {
		t.Fatalf("global verdict = %s, want BLOCKED", rep2.GlobalVerdict())
	}
	if len(rr2.Violations) != 1 {
		t.Fatalf("violations = %d, want 1", len(rr2.Violations))
	}
	ratMustString(t, rr2.Violations[0].Excess, "1/4") // 1/2 - 1/4
}

// TestTwelveComponentsBoundary verifies the 2^12 exhaustive scope and the
// 13-component rejection, including exact worst/best products.
func TestTwelveComponentsBoundary(t *testing.T) {
	m := buildChainMatrix(12, isolation.QInt(1))
	start := time.Now()
	rep, err := isolation.Assess(m)
	elapsed := time.Since(start)
	if err != nil {
		t.Fatalf("12 components must be supported: %v", err)
	}
	t.Logf("Assess(12 components, 4096 assignments) took %s", elapsed)
	rr := rep.Routes[0]
	if rr.AssignmentCount != 4096 {
		t.Fatalf("assignment count = %d, want 4096", rr.AssignmentCount)
	}
	cell := rr.FindCell("P", testBand)
	ratMustString(t, cell.WorstAbsolute, "1")     // all gear 1: product of twelve 1s
	ratMustString(t, cell.BestAbsolute, "1/4096") // all gear 0: (1/2)^12
	for _, c := range m.Components {
		if cell.WorstAssignment[c.ID] != isolation.Gear1 {
			t.Fatalf("worst assignment must set %s=1", c.ID)
		}
		if cell.BestAssignment[c.ID] != isolation.Gear0 {
			t.Fatalf("best assignment must set %s=0", c.ID)
		}
	}
	// Worst == limit 1 exactly -> robust inclusive release.
	if rr.Verdict() != isolation.VerdictRobust {
		t.Fatalf("verdict = %s, want ROBUST (worst equals limit)", rr.Verdict())
	}

	m13 := buildChainMatrix(13, isolation.QInt(1))
	if _, err := isolation.Assess(m13); !errors.Is(err, isolation.ErrTooManyComponents) {
		t.Fatalf("13 components Assess error = %v, want ErrTooManyComponents", err)
	}
}

// TestCycleAndValidationErrors checks defensive DAG/input validation.
func TestCycleAndValidationErrors(t *testing.T) {
	cyclic := &isolation.Matrix{
		Name:          "cycle",
		Source:        "S",
		ExternalPorts: []isolation.PortID{"P"},
		Bands:         []isolation.Band{testBand},
		Topologies: []isolation.Topology{{
			ID: "cyc",
			Edges: []isolation.Edge{
				{ID: "e1", From: "S", To: "A", Coeff: map[isolation.Band]*big.Rat{testBand: isolation.QInt(1)}},
				{ID: "e2", From: "A", To: "S", Coeff: map[isolation.Band]*big.Rat{testBand: isolation.QInt(1)}},
			},
		}},
	}
	if err := cyclic.Validate(); !errors.Is(err, isolation.ErrCycle) {
		t.Fatalf("Validate cycle error = %v, want ErrCycle", err)
	}
	if _, err := isolation.Assess(cyclic); !errors.Is(err, isolation.ErrCycle) {
		t.Fatalf("Assess cycle error = %v, want ErrCycle", err)
	}

	badRef := &isolation.Matrix{
		Source:        "S",
		ExternalPorts: []isolation.PortID{"P"},
		Bands:         []isolation.Band{testBand},
		Topologies: []isolation.Topology{{
			ID: "t",
			Edges: []isolation.Edge{{
				ID: "e", From: "S", To: "P", Component: "GHOST",
				GearCoeff: gearTable(isolation.QInt(1), isolation.QInt(1)),
			}},
		}},
	}
	if err := badRef.Validate(); err == nil {
		t.Fatal("edge referencing undeclared component must fail validation")
	}

	badLimit := &isolation.Matrix{
		Source:        "S",
		ExternalPorts: []isolation.PortID{"P"},
		Bands:         []isolation.Band{testBand},
		Topologies:    []isolation.Topology{{ID: "t"}},
		Limits:        []isolation.PortLimit{{Port: "NOPE", Max: isolation.QInt(1)}},
	}
	if err := badLimit.Validate(); err == nil {
		t.Fatal("limit for undeclared port must fail validation")
	}

	var nilMatrix *isolation.Matrix
	if _, err := isolation.Assess(nilMatrix); !errors.Is(err, isolation.ErrNilMatrix) {
		t.Fatalf("nil matrix error = %v, want ErrNilMatrix", err)
	}
}
