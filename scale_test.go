package framesched_test

import (
	"testing"
	"time"

	"framesched"
)

// buildGroup8 is the deterministic synthetic small group used for the
// scale/interleaving validation: 8 stations on a ring plus chord edges,
// mixed quotas and guard lengths. The proven lower bound is 7 (BS2 has
// 1 U + 2 D + 2*2 guard), and the solver returns L=7 immediately.
func buildGroup8() framesched.Problem {
	stations := make([]framesched.StationSpec, 8)
	for i := range stations {
		stations[i] = framesched.StationSpec{
			ID:            fmtBS(i),
			MinUplink:     1 + i%2,
			MinDownlink:   1 + (i+1)%2,
			GuardSlots:    i % 3,
			MaxServiceGap: 8,
		}
	}
	edges := make([]framesched.Edge, 0, 16)
	for i := 0; i < 8; i++ {
		edges = append(edges, framesched.Edge{A: fmtBS(i), B: fmtBS((i + 1) % 8)})
		edges = append(edges, framesched.Edge{A: fmtBS(i), B: fmtBS((i + 3) % 8)})
	}
	return framesched.Problem{Stations: stations, Edges: edges, MaxFrameLen: 14}
}

func fmtBS(i int) string {
	return "BS" + string(rune('0'+i))
}

func TestGroup8Synthetic(t *testing.T) {
	p := buildGroup8()
	start := time.Now()
	sol, err := framesched.Solve(p)
	wall := time.Since(start)
	if err != nil {
		t.Fatalf("Solve group8: %v", err)
	}
	assertValid(t, p, sol)
	if sol.FrameLen != 7 {
		t.Fatalf("FrameLen = %d, want 7", sol.FrameLen)
	}
	if len(sol.LengthsTried) != 1 || sol.LengthsTried[0] != 7 {
		t.Fatalf("LengthsTried = %v, want [7]", sol.LengthsTried)
	}
	if wall > 2*time.Second {
		t.Fatalf("solve took %v, expected well under 2s for the small group", wall)
	}
	t.Logf("group8 solved L=%d wall=%v nodes=%d patterns=%d",
		sol.FrameLen, wall, sol.Stats.CSPNodes, sol.Stats.PatternsConsidered)
	if err := framesched.VerifySolution(p, sol); err != nil {
		t.Fatalf("re-verify: %v", err)
	}
	assertShortest(t, p, sol)
}

// TestGroup10NoEdgesIndependent checks that a larger loose group with no
// adjacency edges solves each station independently and stays fast; this is
// the "normal many stations" path and also exercises output alignment.
func TestGroup10NoEdgesIndependent(t *testing.T) {
	stations := make([]framesched.StationSpec, 10)
	for i := range stations {
		stations[i] = framesched.StationSpec{
			ID:            "N" + string(rune('A'+i)),
			MinUplink:     1 + i%3,
			MinDownlink:   1 + (i+1)%3,
			GuardSlots:    i % 2,
			MaxServiceGap: 12,
		}
	}
	p := framesched.Problem{Stations: stations, MaxFrameLen: 16}
	start := time.Now()
	sol, err := framesched.Solve(p)
	wall := time.Since(start)
	if err != nil {
		t.Fatalf("Solve group10: %v", err)
	}
	assertValid(t, p, sol)
	if len(sol.Stations) != 10 {
		t.Fatalf("expected 10 schedules, got %d", len(sol.Stations))
	}
	if wall > 2*time.Second {
		t.Fatalf("solve took %v", wall)
	}
	t.Logf("group10 solved L=%d wall=%v", sol.FrameLen, wall)
}

// TestGroupWithAnchorsAndDenseAdjacency exercises several anchors together
// with a dense edge set; every anchor must hold and every edge must be
// conflict-free.
func TestGroupWithAnchorsAndDenseAdjacency(t *testing.T) {
	ids := []string{"G0", "G1", "G2", "G3", "G4"}
	stations := make([]framesched.StationSpec, len(ids))
	for i, id := range ids {
		stations[i] = framesched.StationSpec{
			ID:            id,
			MinUplink:     1,
			MinDownlink:   1,
			GuardSlots:    i % 2,
			MaxServiceGap: 10,
			Anchor: &framesched.Anchor{
				StationID: id,
				Slot:      i % 4,
				Dir:       framesched.Uplink,
			},
		}
	}
	var edges []framesched.Edge
	for i := 0; i < len(ids); i++ {
		for j := i + 1; j < len(ids); j++ {
			edges = append(edges, framesched.Edge{A: ids[i], B: ids[j]})
		}
	}
	p := framesched.Problem{Stations: stations, Edges: edges, MaxFrameLen: 12}
	sol, err := framesched.Solve(p)
	if err != nil {
		t.Fatalf("Solve dense anchored group: %v", err)
	}
	assertValid(t, p, sol)
	for i, id := range ids {
		a := stations[i].Anchor
		if got := sol.Stations[i].Dir[a.Slot]; got != a.Dir {
			t.Fatalf("anchor %s slot %d = %s want %s", id, a.Slot, got, a.Dir)
		}
	}
}
