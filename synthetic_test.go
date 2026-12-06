package adpcmseam_test

import (
	"fmt"
	"math/rand"
	"strings"
	"testing"

	"adpcmseam"
)

// TestSyntheticSeededReplay is a local, offline synthetic validation:
// for many seeded random code pairs it chooses a true starting state, decodes
// the ground-truth path, and derives error-bearing witnesses from samples at
// shuffled positions that interleave the segment-one side, the seam and the
// segment-two side. The analyzer must (a) keep the true seam state feasible,
// (b) attach a fully verifying start to every enumerated seam point, and
// (c) answer pointwise lookup for the true seam.
func TestSyntheticSeededReplay(t *testing.T) {
	r := adpcmseam.DefaultRule()
	rng := rand.New(rand.NewSource(20261207))

	for trial := 0; trial < 30; trial++ {
		n1 := 1 + rng.Intn(6)
		n2 := 1 + rng.Intn(6)
		codes1 := make([]int, n1)
		codes2 := make([]int, n2)
		for i := range codes1 {
			codes1[i] = rng.Intn(16)
		}
		for i := range codes2 {
			codes2[i] = rng.Intn(16)
		}
		allCodes := append(append([]int{}, codes1...), codes2...)

		trueStart := adpcmseam.State{
			Sample: int32(rng.Intn(2001) - 1000), // [-1000,1000]
			Index:  rng.Intn(89),
		}
		truth, err := adpcmseam.Replay(r, allCodes, trueStart)
		if err != nil {
			t.Fatalf("trial %d: ground-truth replay: %v", trial, err)
		}
		seamAt := n1
		trueSeam := truth[seamAt]

		// Pick a shuffled set of witness positions that always includes the
		// seam and at least one position on each side.
		positions := map[int]bool{0: true, seamAt: true, len(allCodes): true}
		for p := 1; p < len(allCodes); p++ {
			if rng.Intn(2) == 0 {
				positions[p] = true
			}
		}
		if len(positions) < 3 {
			positions[1] = true
		}
		posList := make([]int, 0, len(positions))
		for p := range positions {
			posList = append(posList, p)
		}
		rng.Shuffle(len(posList), func(i, j int) { posList[i], posList[j] = posList[j], posList[i] })

		ws := make([]adpcmseam.Witness, 0, len(posList))
		for k, p := range posList {
			ws = append(ws, adpcmseam.Witness{
				ID:    fmt.Sprintf("t%d-w%d-pos%d", trial, k, p),
				At:    p,
				Value: truth[p].Sample,
				Error: int32(1 + rng.Intn(25)),
				Note:  "synthetic error-bearing corroboration",
			})
		}

		idx := trueStart.Index
		req := adpcmseam.Request{
			Rule:   r,
			First:  adpcmseam.Segment{Name: fmt.Sprintf("A-%d", trial), Codes: codes1},
			Second: adpcmseam.Segment{Name: fmt.Sprintf("B-%d", trial), Codes: codes2},
			Start: adpcmseam.StartSpec{
				SampleLo: trueStart.Sample - 2,
				SampleHi: trueStart.Sample + 2,
				Index:    &idx,
			},
			Witnesses: ws,
		}

		rep, err := adpcmseam.Analyze(req)
		if err != nil {
			t.Fatalf("trial %d: analyze: %v", trial, err)
		}
		if !rep.Feasible() {
			t.Fatalf("trial %d: true path was rejected; codes1=%v codes2=%v start=%+v witnesses=%+v",
				trial, codes1, codes2, trueStart, ws)
		}

		// The true seam state must be covered by a reported range.
		covered := false
		for _, rg := range rep.Ranges {
			if rg.Index == trueSeam.Index &&
				trueSeam.Sample >= rg.SampleLo && trueSeam.Sample <= rg.SampleHi {
				covered = true
				break
			}
		}
		if !covered {
			t.Fatalf("trial %d: true seam %+v not covered by ranges %+v", trial, trueSeam, rep.Ranges)
		}

		// Narrow start range => each trajectory interval is at most 5 wide;
		// with a fixed index there is exactly one trajectory.
		if n := rep.CountSeamStates(); n > 16 {
			t.Fatalf("trial %d: unexpectedly wide seam enumeration: %d", trial, n)
		}

		// Pointwise linkage: every enumerated seam state gets a start whose
		// full two-segment replay reproduces that seam and all witnesses.
		checked := int64(0)
		rep.EachSeamState(func(p adpcmseam.SeamPoint) bool {
			checked++
			path, err := adpcmseam.Replay(r, allCodes,
				adpcmseam.State{Sample: p.Start.Sample, Index: p.Start.Index})
			if err != nil {
				t.Errorf("trial %d: linked replay error: %v", trial, err)
				return true
			}
			if path[seamAt] != p.Seam {
				t.Errorf("trial %d: linked start %+v -> seam %+v, want %+v",
					trial, p.Start, path[seamAt], p.Seam)
			}
			if err := adpcmseam.VerifyWitnesses(path, ws); err != nil {
				t.Errorf("trial %d: linked start violates evidence: %v", trial, err)
			}
			return true
		})
		if checked != rep.CountSeamStates() {
			t.Fatalf("trial %d: enumerated %d of %d seam states", trial, checked, rep.CountSeamStates())
		}

		// Direct lookup of the ground-truth seam must succeed and verify.
		st, ok := rep.WitnessForSeam(trueSeam.Sample, trueSeam.Index)
		if !ok {
			t.Fatalf("trial %d: WitnessForSeam(true seam %+v) failed", trial, trueSeam)
		}
		path, err := adpcmseam.Replay(r, allCodes, adpcmseam.State{Sample: st.Sample, Index: st.Index})
		if err != nil {
			t.Fatalf("trial %d: lookup replay: %v", trial, err)
		}
		if path[seamAt] != trueSeam {
			t.Fatalf("trial %d: lookup start %+v produced %+v, want truth %+v",
				trial, st, path[seamAt], trueSeam)
		}
		if err := adpcmseam.VerifyWitnesses(path, ws); err != nil {
			t.Fatalf("trial %d: lookup start violates witnesses: %v", trial, err)
		}
	}
}

// TestSyntheticStorylineExclusionEndToEnd mirrors the forensic narrative with
// fully synthetic data: a known true pair of segments, loose corroboration
// around the seam keeps the seam feasible; a new tight contradictory witness
// excludes it and the explanation names the new evidence ID.
func TestSyntheticStorylineExclusionEndToEnd(t *testing.T) {
	r := adpcmseam.DefaultRule()
	// Deterministic synthetic evidence derived from a known replay.
	codes1 := []int{7, 0, 12}
	codes2 := []int{4, 15, 1}
	start := adpcmseam.State{Sample: 1234, Index: 10}
	allCodes := append(append([]int{}, codes1...), codes2...)
	truth, err := adpcmseam.Replay(r, allCodes, start)
	if err != nil {
		t.Fatal(err)
	}
	seamAt := len(codes1)
	t.Logf("synthetic storyline true seam state: %+v", truth[seamAt])

	base := adpcmseam.Request{
		Rule:   r,
		First:  adpcmseam.Segment{Name: "recording-A", Codes: codes1},
		Second: adpcmseam.Segment{Name: "recording-B", Codes: codes2},
		Start:  adpcmseam.StartSpec{SampleLo: start.Sample - 5, SampleHi: start.Sample + 5, Index: &start.Index},
		Witnesses: []adpcmseam.Witness{
			{ID: "synth-before-1", At: 1, Value: truth[1].Sample, Error: 40},
			{ID: "synth-seam", At: seamAt, Value: truth[seamAt].Sample, Error: 40},
			{ID: "synth-after-1", At: seamAt + 1, Value: truth[seamAt+1].Sample, Error: 40},
		},
	}
	rep, err := adpcmseam.Analyze(base)
	if err != nil {
		t.Fatal(err)
	}
	if !rep.Feasible() {
		t.Fatalf("base synthetic case must be feasible; trajectories=%+v", rep.Trajectories)
	}

	// New evidence claims a post-seam sample far outside the true path band
	// with a tiny error -> it must exclude the originally feasible seam.
	newW := adpcmseam.Witness{
		ID:    "synth-NEW-contradiction",
		At:    seamAt + 2,
		Value: 20000,
		Error: 0,
		Note:  "新增的高精度旁证，与重放路径矛盾",
	}
	after, ex, err := adpcmseam.ExplainAdditions(base, []adpcmseam.Witness{newW})
	if err != nil {
		t.Fatal(err)
	}
	if after.Feasible() {
		t.Fatalf("new contradictory evidence should exclude all seams: %+v", after.Ranges)
	}
	if len(ex.Removed) == 0 {
		t.Fatal("expected removed intervals in explanation")
	}
	named := false
	for _, ri := range ex.Removed {
		for _, c := range ri.Causes {
			if c.ID == newW.ID {
				named = true
			}
		}
		if strings.Contains(ri.Detail, newW.ID) {
			named = true
		}
	}
	if !named {
		t.Fatalf("explanation did not attribute exclusion to %q: %s", newW.ID, ex.Text())
	}
}
