package framesched_test

import (
	"errors"
	"strings"
	"testing"

	"framesched"
)

func dirs(s string) []framesched.Direction {
	out := make([]framesched.Direction, len(s))
	for i, c := range s {
		d, err := framesched.ParseDirection(string(c))
		if err != nil {
			panic(err)
		}
		out[i] = d
	}
	return out
}

// TestVerifyCatchesWrapGuard builds a sequence whose internal changes all
// have the required guard but whose frame-end -> frame-start change does
// not: U I U I D with G=1. The cyclic boundary is D@4 -> U@0, adjacent,
// with zero silent slots. A linear-only checker would accept it.
func TestVerifyCatchesWrapGuard(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{{
			ID: "X", MinUplink: 1, MinDownlink: 1,
			GuardSlots: 1, MaxServiceGap: 8,
		}},
		MaxFrameLen: 8,
	}
	bad := &framesched.Solution{
		FrameLen: 5,
		Stations: []framesched.StationSchedule{{ID: "X", Dir: dirs("UIUID")}},
	}
	err := framesched.VerifySolution(p, bad)
	if err == nil {
		t.Fatal("expected wrap guard violation, Verify returned nil")
	}
	if !strings.Contains(err.Error(), "wrap-around direction change") {
		t.Fatalf("error should mention wrap-around change, got: %v", err)
	}
}

// TestVerifyCatchesWrapGap builds a sequence with a long idle run that only
// becomes over-limit when the trailing and leading idle runs merge across
// the frame boundary: U D I I I I with MaxServiceGap=3 (max idle 2).
// The wrap run is four idle slots (positions 2..5).
func TestVerifyCatchesWrapGap(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{{
			ID: "X", MinUplink: 1, MinDownlink: 1,
			GuardSlots: 0, MaxServiceGap: 3,
		}},
		MaxFrameLen: 8,
	}
	bad := &framesched.Solution{
		FrameLen: 6,
		Stations: []framesched.StationSchedule{{ID: "X", Dir: dirs("UDIIII")}},
	}
	err := framesched.VerifySolution(p, bad)
	if err == nil {
		t.Fatal("expected wrap gap violation, Verify returned nil")
	}
	if !strings.Contains(err.Error(), "wrap-around service gap") ||
		!strings.Contains(err.Error(), "exceeds MaxServiceGap") {
		t.Fatalf("error should mention wrap service gap, got: %v", err)
	}
}

// TestVerifyCatchesAdjacency checks the same-slot opposite-direction rule
// independently of the solver.
func TestVerifyCatchesAdjacency(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{
			{ID: "A", MinUplink: 1, MinDownlink: 1, GuardSlots: 0, MaxServiceGap: 8},
			{ID: "B", MinUplink: 1, MinDownlink: 1, GuardSlots: 0, MaxServiceGap: 8},
		},
		Edges:       []framesched.Edge{{A: "A", B: "B"}},
		MaxFrameLen: 4,
	}
	bad := &framesched.Solution{
		FrameLen: 2,
		Stations: []framesched.StationSchedule{
			{ID: "A", Dir: dirs("UD"), CountUplink: 1, CountDownlink: 1, MaxServiceGap: 1, MaxIdleRun: 0},
			{ID: "B", Dir: dirs("DU"), CountUplink: 1, CountDownlink: 1, MaxServiceGap: 1, MaxIdleRun: 0},
		},
	}
	err := framesched.VerifySolution(p, bad)
	if err == nil {
		t.Fatal("expected adjacency violation, Verify returned nil")
	}
	if !strings.Contains(err.Error(), "adjacency violation") {
		t.Fatalf("error should mention adjacency violation, got: %v", err)
	}
}

// TestVerifyRejectsTamperedSolution takes a real solution and mutates one
// slot; the independent verifier must notice (quota/statistics/constraint).
func TestVerifyRejectsTamperedSolution(t *testing.T) {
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
	if err := framesched.VerifySolution(p, sol); err != nil {
		t.Fatalf("baseline solution should verify: %v", err)
	}
	sol.Stations[0].Dir[1] = framesched.Uplink // was Idle in UIDI
	if err := framesched.VerifySolution(p, sol); err == nil {
		t.Fatal("tampered solution should fail verification")
	}
}

// TestInvalidInputs exercises structural validation boundaries.
func TestInvalidInputs(t *testing.T) {
	good := framesched.StationSpec{ID: "A", MinUplink: 1, MinDownlink: 1, GuardSlots: 0, MaxServiceGap: 4}

	cases := []struct {
		name  string
		p     framesched.Problem
		field string
	}{
		{"no stations", framesched.Problem{MaxFrameLen: 4}, "Stations"},
		{"zero cap", framesched.Problem{Stations: []framesched.StationSpec{good}, MaxFrameLen: 0}, "MaxFrameLen"},
		{"negative cap", framesched.Problem{Stations: []framesched.StationSpec{good}, MaxFrameLen: -1}, "MaxFrameLen"},
		{"empty id", framesched.Problem{Stations: []framesched.StationSpec{{ID: "  ", MinUplink: 1, MinDownlink: 1, MaxServiceGap: 4}}, MaxFrameLen: 4}, "ID"},
		{"duplicate id", framesched.Problem{Stations: []framesched.StationSpec{good, good}, MaxFrameLen: 4}, "duplicate"},
		{"zero uplink quota", framesched.Problem{Stations: []framesched.StationSpec{{ID: "A", MinUplink: 0, MinDownlink: 1, MaxServiceGap: 4}}, MaxFrameLen: 4}, "MinUplink"},
		{"negative downlink quota", framesched.Problem{Stations: []framesched.StationSpec{{ID: "A", MinUplink: 1, MinDownlink: -1, MaxServiceGap: 4}}, MaxFrameLen: 4}, "MinDownlink"},
		{"negative guard", framesched.Problem{Stations: []framesched.StationSpec{{ID: "A", MinUplink: 1, MinDownlink: 1, GuardSlots: -1, MaxServiceGap: 4}}, MaxFrameLen: 4}, "GuardSlots"},
		{"zero max gap", framesched.Problem{Stations: []framesched.StationSpec{{ID: "A", MinUplink: 1, MinDownlink: 1, MaxServiceGap: 0}}, MaxFrameLen: 4}, "MaxServiceGap"},
		{"unknown edge endpoint", framesched.Problem{
			Stations:    []framesched.StationSpec{good},
			Edges:       []framesched.Edge{{A: "A", B: "Ghost"}},
			MaxFrameLen: 4,
		}, "Edges[0].B"},
		{"self edge", framesched.Problem{
			Stations:    []framesched.StationSpec{good},
			Edges:       []framesched.Edge{{A: "A", B: "A"}},
			MaxFrameLen: 4,
		}, "self-edge"},
		{"anchor wrong owner", framesched.Problem{
			Stations: []framesched.StationSpec{{ID: "A", MinUplink: 1, MinDownlink: 1, MaxServiceGap: 4,
				Anchor: &framesched.Anchor{StationID: "B", Slot: 0, Dir: framesched.Uplink}}},
			MaxFrameLen: 4,
		}, "Anchor.StationID"},
		{"anchor negative slot", framesched.Problem{
			Stations: []framesched.StationSpec{{ID: "A", MinUplink: 1, MinDownlink: 1, MaxServiceGap: 4,
				Anchor: &framesched.Anchor{StationID: "A", Slot: -1, Dir: framesched.Uplink}}},
			MaxFrameLen: 4,
		}, "Anchor.Slot"},
		{"anchor bad dir", framesched.Problem{
			Stations: []framesched.StationSpec{{ID: "A", MinUplink: 1, MinDownlink: 1, MaxServiceGap: 4,
				Anchor: &framesched.Anchor{StationID: "A", Slot: 0, Dir: framesched.Idle}}},
			MaxFrameLen: 4,
		}, "Anchor.Dir"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := framesched.ValidateProblem(tc.p)
			if err == nil {
				t.Fatalf("ValidateProblem expected error containing %q", tc.field)
			}
			var inv *framesched.InvalidInputError
			if !errors.As(err, &inv) {
				t.Fatalf("expected *InvalidInputError, got %T: %v", err, err)
			}
			if !strings.Contains(err.Error(), tc.field) {
				t.Fatalf("error %q does not mention field %q", err.Error(), tc.field)
			}
			if _, solErr := framesched.Solve(tc.p); !errors.As(solErr, &inv) {
				t.Fatalf("Solve should reject invalid input with *InvalidInputError, got %v", solErr)
			}
		})
	}
}

// TestNoSolutionBelowLowerBound checks the cap < proven lower bound path.
func TestNoSolutionBelowLowerBound(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{{
			ID: "S1", MinUplink: 2, MinDownlink: 2, GuardSlots: 1, MaxServiceGap: 10,
		}},
		MaxFrameLen: 4, // lower bound = 2+2+2 = 6
	}
	_, err := framesched.Solve(p)
	var ns *framesched.NoSolutionError
	if !errors.As(err, &ns) {
		t.Fatalf("expected *NoSolutionError, got %T: %v", err, err)
	}
	if ns.LowerBound != 6 || ns.MaxFrameLen != 4 {
		t.Fatalf("unexpected error fields: %+v", ns)
	}
	if len(ns.Tried) != 0 {
		t.Fatalf("no length should be tried when cap < lower bound, got %v", ns.Tried)
	}
}

// TestNoSolutionGuardExceedsGap checks the contradictory per-station
// combination G idle guards require distance G+1 but MaxServiceGap is
// smaller; every candidate length is searched and recorded.
func TestNoSolutionGuardExceedsGap(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{{
			ID: "S1", MinUplink: 1, MinDownlink: 1,
			GuardSlots: 2, MaxServiceGap: 2, // max idle run 1 < guard 2
		}},
		MaxFrameLen: 8,
	}
	_, err := framesched.Solve(p)
	var ns *framesched.NoSolutionError
	if !errors.As(err, &ns) {
		t.Fatalf("expected *NoSolutionError, got %T: %v", err, err)
	}
	want := []int{6, 7, 8} // lb = 1+1+2*2 = 6
	if len(ns.Tried) != len(want) {
		t.Fatalf("Tried = %v, want %v", ns.Tried, want)
	}
	for i := range want {
		if ns.Tried[i] != want[i] {
			t.Fatalf("Tried = %v, want %v", ns.Tried, want)
		}
	}
	if !strings.Contains(err.Error(), "no feasible frame") {
		t.Fatalf("error message unexpected: %v", err)
	}
}

// TestNoSolutionAnchorBeyondCap checks an anchor slot outside the cap.
func TestNoSolutionAnchorBeyondCap(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{{
			ID: "S1", MinUplink: 1, MinDownlink: 1, GuardSlots: 0, MaxServiceGap: 8,
			Anchor: &framesched.Anchor{StationID: "S1", Slot: 7, Dir: framesched.Uplink},
		}},
		MaxFrameLen: 4,
	}
	_, err := framesched.Solve(p)
	var ns *framesched.NoSolutionError
	if !errors.As(err, &ns) {
		t.Fatalf("expected *NoSolutionError, got %T: %v", err, err)
	}
	if ns.LowerBound != 8 {
		t.Fatalf("LowerBound = %d, want 8 (anchor slot 7 needs L>=8)", ns.LowerBound)
	}
}

// TestNoSolutionAnchorEdgeContradiction checks two adjacent stations whose
// anchors pin the same absolute slot to opposite directions; the adjacency
// rule makes every length infeasible and the loop records all tried lengths.
func TestNoSolutionAnchorEdgeContradiction(t *testing.T) {
	p := framesched.Problem{
		Stations: []framesched.StationSpec{
			{ID: "A", MinUplink: 1, MinDownlink: 1, GuardSlots: 0, MaxServiceGap: 8,
				Anchor: &framesched.Anchor{StationID: "A", Slot: 0, Dir: framesched.Uplink}},
			{ID: "B", MinUplink: 1, MinDownlink: 1, GuardSlots: 0, MaxServiceGap: 8,
				Anchor: &framesched.Anchor{StationID: "B", Slot: 0, Dir: framesched.Downlink}},
		},
		Edges:       []framesched.Edge{{A: "A", B: "B"}},
		MaxFrameLen: 4,
	}
	_, err := framesched.Solve(p)
	var ns *framesched.NoSolutionError
	if !errors.As(err, &ns) {
		t.Fatalf("expected *NoSolutionError, got %T: %v", err, err)
	}
	if want := []int{2, 3, 4}; !equalInts(ns.Tried, want) {
		t.Fatalf("Tried = %v, want %v", ns.Tried, want)
	}
}
