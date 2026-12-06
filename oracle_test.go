package adpcmseam_test

import (
	"fmt"
	"math/rand"
	"testing"

	"adpcmseam"
)

// TestIntervalSolverMatchesBruteForce is an independent oracle for the
// backward interval propagation. For many random short code pairs and random
// error bands it exhaustively enumerates every integer starting sample in a
// small range with a direct Replay + VerifyWitnesses, then compares the exact
// feasible start interval and seam interval produced by Analyze. It also
// checks contiguity (no hidden holes) and pointwise linkage for every brute
// force seam sample.
func TestIntervalSolverMatchesBruteForce(t *testing.T) {
	r := adpcmseam.DefaultRule()
	rng := rand.New(rand.NewSource(424242))

	for trial := 0; trial < 300; trial++ {
		n1 := rng.Intn(5) // may be 0
		n2 := rng.Intn(5)
		codes1 := make([]int, n1)
		codes2 := make([]int, n2)
		for i := range codes1 {
			codes1[i] = rng.Intn(16)
		}
		for i := range codes2 {
			codes2[i] = rng.Intn(16)
		}
		allCodes := append(append([]int{}, codes1...), codes2...)
		seamAt := n1
		n := len(allCodes)

		i0 := rng.Intn(89)
		L := int32(-15 + rng.Intn(10)) // [-15,-6]
		H := L + int32(rng.Intn(25))   // width 0..24

		// Random witnesses: sometimes derived loosely from a random path,
		// sometimes arbitrary bands, so both consistent and contradictory
		// constraints are exercised.
		var ws []adpcmseam.Witness
		nW := rng.Intn(4)
		for k := 0; k < nW; k++ {
			at := rng.Intn(n + 1)
			var value int32
			err := int32(rng.Intn(40))
			if rng.Intn(2) == 0 && n > 0 {
				// Derive from one concrete replay so this witness is often
				// satisfiable for at least some starts.
				probe, _ := adpcmseam.Replay(r, allCodes, adpcmseam.State{
					Sample: L + int32(rng.Intn(int(H-L)+1)),
					Index:  i0,
				})
				value = probe[at].Sample
			} else {
				value = int32(rng.Intn(4001) - 2000)
			}
			ws = append(ws, adpcmseam.Witness{
				ID:    fmt.Sprintf("oracle-w%d-%d", trial, k),
				At:    at,
				Value: value,
				Error: err,
			})
		}

		idx := i0
		req := adpcmseam.Request{
			Rule:      r,
			First:     adpcmseam.Segment{Codes: codes1},
			Second:    adpcmseam.Segment{Codes: codes2},
			Start:     adpcmseam.StartSpec{SampleLo: L, SampleHi: H, Index: &idx},
			Witnesses: ws,
		}
		rep, err := adpcmseam.Analyze(req)
		if err != nil {
			t.Fatalf("trial %d: analyze error: %v", trial, err)
		}
		if len(rep.Trajectories) != 1 {
			t.Fatalf("trial %d: fixed index must yield exactly 1 trajectory, got %d", trial, len(rep.Trajectories))
		}
		tr := rep.Trajectories[0]

		// Brute-force oracle.
		bruteStarts := map[int32]bool{}
		bruteSeams := map[int32]bool{}
		for s := L; s <= H; s++ {
			path, perr := adpcmseam.Replay(r, allCodes, adpcmseam.State{Sample: s, Index: i0})
			if perr != nil {
				t.Fatalf("trial %d: replay: %v", trial, perr)
			}
			if adpcmseam.VerifyWitnesses(path, ws) == nil {
				bruteStarts[s] = true
				bruteSeams[path[seamAt].Sample] = true
			}
		}

		if len(bruteStarts) == 0 {
			if tr.Feasible || rep.Feasible() {
				t.Fatalf("trial %d: oracle found no feasible start but solver reports feasible: tr=%+v ranges=%+v ws=%+v",
					trial, tr, rep.Ranges, ws)
			}
			continue
		}

		if !tr.Feasible {
			t.Fatalf("trial %d: oracle found %d feasible starts but solver infeasible; ws=%+v",
				trial, len(bruteStarts), ws)
		}

		var bLo, bHi int32
		first := true
		for s := range bruteStarts {
			if first || s < bLo {
				bLo = s
			}
			if first || s > bHi {
				bHi = s
			}
			first = false
		}
		if tr.StartLo != bLo || tr.StartHi != bHi {
			t.Fatalf("trial %d: start interval solver=[%d,%d] oracle=[%d,%d]",
				trial, tr.StartLo, tr.StartHi, bLo, bHi)
		}
		// The exact feasible set must be a contiguous interval.
		for s := bLo; s <= bHi; s++ {
			if !bruteStarts[s] {
				t.Fatalf("trial %d: solver interval contains hole at start sample %d", trial, s)
			}
		}
		if len(bruteStarts) != int(bHi-bLo)+1 {
			t.Fatalf("trial %d: feasible start set not contiguous: %d values in [%d,%d]",
				trial, len(bruteStarts), bLo, bHi)
		}

		var yLo, yHi int32
		first = true
		for y := range bruteSeams {
			if first || y < yLo {
				yLo = y
			}
			if first || y > yHi {
				yHi = y
			}
			first = false
		}
		if tr.SeamLo != yLo || tr.SeamHi != yHi {
			t.Fatalf("trial %d: seam interval solver=[%d,%d] oracle=[%d,%d] (seam index %d)",
				trial, tr.SeamLo, tr.SeamHi, yLo, yHi, tr.SeamIndex)
		}
		if len(bruteSeams) != int(yHi-yLo)+1 {
			t.Fatalf("trial %d: seam image has holes: %d values in [%d,%d]", trial, len(bruteSeams), yLo, yHi)
		}

		// Every brute-force seam sample must be pointwise linkable to a
		// verified start through the public lookup.
		for y := range bruteSeams {
			st, ok := rep.WitnessForSeam(y, tr.SeamIndex)
			if !ok {
				t.Fatalf("trial %d: WitnessForSeam(%d,%d) missing; ranges=%+v", trial, y, tr.SeamIndex, rep.Ranges)
			}
			path, err := adpcmseam.Replay(r, allCodes, adpcmseam.State{Sample: st.Sample, Index: st.Index})
			if err != nil {
				t.Fatalf("trial %d: linked replay: %v", trial, err)
			}
			if path[seamAt].Sample != y || path[seamAt].Index != tr.SeamIndex {
				t.Fatalf("trial %d: linked start %+v produced seam %+v, want (%d,%d)",
					trial, st, path[seamAt], y, tr.SeamIndex)
			}
			if err := adpcmseam.VerifyWitnesses(path, ws); err != nil {
				t.Fatalf("trial %d: linked start violates evidence: %v", trial, err)
			}
		}
	}
}
