package blockshrink

import (
	"errors"
	"math/rand"
	"testing"
)

// TestRandomSyntheticProperty generates many small synthetic layouts with
// random fixed blocks, fragmentation, transit counts and snapshot sharing.
// For every case it either asserts a stable, explained PlanError or executes
// the returned plan through the replayer and checks all logical reads plus
// the final prefix/tail/transit reference invariants.
func TestRandomSyntheticProperty(t *testing.T) {
	rng := rand.New(rand.NewSource(20261207))
	const iterations = 300

	acceptableCodes := map[ReasonCode]bool{
		ReasonFixedInTail:                 true,
		ReasonInsufficientSpace:           true,
		ReasonRunTooLargeForPrefixSegment: true,
		ReasonNoContiguousPlacement:       true,
		ReasonNoMoveSpace:                 true,
	}

	successes := 0
	rejections := map[ReasonCode]int{}
	interruptChecks := 0

	for it := 0; it < iterations; it++ {
		req := randomRequest(rng)
		plan, err := NewPlan(req)
		if err != nil {
			var pe *PlanError
			if !errors.As(err, &pe) {
				t.Fatalf("iter %d: non-PlanError %T: %v\nrequest=%+v", it, err, err, req)
			}
			if pe.Code == ReasonInvalidInput || !acceptableCodes[pe.Code] {
				t.Fatalf("iter %d: unexpected planner error %s: %s\nrequest=%+v", it, pe.Code, pe.Message, req)
			}
			rejections[pe.Code]++
			continue
		}
		successes++

		rp, err := NewReplayer(req, plan)
		if err != nil {
			t.Fatalf("iter %d: NewReplayer: %v", it, err)
		}
		rep, err := rp.RunAll()
		if err != nil {
			t.Fatalf("iter %d: RunAll: %v\nsteps=%v", it, err, formatSteps(plan.Steps))
		}
		if !rep.OK {
			t.Fatalf("iter %d: verify failures: %v\nrequest=%+v\nsteps=%v", it, rep.Failures, req, formatSteps(plan.Steps))
		}

		// Final layout invariants.
		rc := rp.ReferenceCount()
		for _, ri := range plan.Runs {
			loc, ok := rp.CurrentLocation(ri.ID)
			if !ok {
				t.Fatalf("iter %d: run %s missing", it, ri.ID)
			}
			if loc.End() > BlockID(req.PrefixLength) {
				t.Fatalf("iter %d: run %s final %s outside prefix P=%d", it, ri.ID, loc, req.PrefixLength)
			}
			for _, b := range loc.Blocks() {
				if rc[b] != len(ri.Refs) {
					t.Fatalf("iter %d: run %s block %d refcount=%d want %d", it, ri.ID, b, rc[b], len(ri.Refs))
				}
			}
		}
		for b := BlockID(req.PrefixLength); b < BlockID(req.TotalBlocks); b++ {
			if rc[b] != 0 {
				t.Fatalf("iter %d: tail block %d still referenced (%d)", it, b, rc[b])
			}
		}
		for b := BlockID(req.TotalBlocks); b < BlockID(req.TotalBlocks+req.TransitBlocks); b++ {
			if rc[b] != 0 {
				t.Fatalf("iter %d: transit block %d still referenced (%d)", it, b, rc[b])
			}
		}
		if rp.CopyCount() != len(plan.Steps) {
			t.Fatalf("iter %d: copy count %d != steps %d", it, rp.CopyCount(), len(plan.Steps))
		}

		// For roughly half of the successful plans, interrupt at a random
		// step/phase on a fresh replayer and verify there too.
		if len(plan.Steps) > 0 && rng.Intn(2) == 0 {
			i := rng.Intn(len(plan.Steps))
			phase := []Phase{PhaseAfterCopy, PhaseAfterCommit}[rng.Intn(2)]
			rp2, err := NewReplayer(req, plan)
			if err != nil {
				t.Fatal(err)
			}
			rep2, err := rp2.RunUntil(i, phase)
			if err != nil {
				t.Fatalf("iter %d: RunUntil(%d,%s): %v", it, i, phase, err)
			}
			if !rep2.OK {
				t.Fatalf("iter %d: interrupt verify at step %d %s failed: %v", it, i, phase, rep2.Failures)
			}
			interruptChecks++
		}
	}

	t.Logf("random property: %d plans succeeded, %d rejected; rejection counts=%v; random interrupt checks=%d",
		successes, iterations-successes, rejections, interruptChecks)
	if successes < 50 {
		t.Fatalf("only %d successful random plans, expected broad coverage", successes)
	}
}

// randomRequest builds a valid small synthetic request by carving runs out
// of a block occupancy array and optionally sharing some runs across
// snapshot views.
func randomRequest(rng *rand.Rand) Request {
	N := int64(rng.Intn(11) + 8) // 8..18
	P := int64(rng.Intn(int(N)) + 1)
	K := int64(rng.Intn(5)) // 0..4
	bs := 16

	occupied := make([]bool, N)
	var fixed []BlockID
	nFixed := rng.Intn(3) // 0..2
	for i := 0; i < nFixed; i++ {
		b := BlockID(rng.Intn(int(N)))
		if !occupied[b] {
			occupied[b] = true
			fixed = append(fixed, b)
		}
	}

	type placedRun struct {
		start   int64
		length  int64
		logical int64
	}
	var runs []placedRun
	logicalCursor := int64(0)
	nRuns := rng.Intn(5) + 2 // 2..6
	for r := 0; r < nRuns; r++ {
		L := int64(rng.Intn(3) + 1) // 1..3
		placed := false
		for attempt := 0; attempt < 80; attempt++ {
			start := int64(rng.Intn(int(N - L + 1)))
			ok := true
			for j := int64(0); j < L; j++ {
				if occupied[start+j] {
					ok = false
					break
				}
			}
			if !ok {
				continue
			}
			for j := int64(0); j < L; j++ {
				occupied[start+j] = true
			}
			runs = append(runs, placedRun{start: start, length: L, logical: logicalCursor})
			logicalCursor += L
			placed = true
			break
		}
		if !placed {
			break
		}
	}

	req := Request{
		TotalBlocks:   N,
		PrefixLength:  P,
		TransitBlocks: K,
		BlockSize:     bs,
		Fixed:         fixed,
		ViewSizes:     map[string]int64{"vol": logicalCursor},
		Seed:          rng.Uint64(),
	}
	for _, rn := range runs {
		req.Segments = append(req.Segments, Segment{
			View: "vol", Logical: rn.logical, Length: rn.length, Phys: BlockID(rn.start),
		})
	}
	// Optional snapshot sharing: duplicate a subset of runs into snap views
	// at the same logical positions (mirroring a snapshot of the volume).
	for _, rn := range runs {
		if rng.Intn(100) < 45 {
			req.Segments = append(req.Segments, Segment{
				View: "snap-a", Logical: rn.logical, Length: rn.length, Phys: BlockID(rn.start),
			})
			req.ViewSizes["snap-a"] = logicalCursor
		}
		if rng.Intn(100) < 30 {
			req.Segments = append(req.Segments, Segment{
				View: "snap-b", Logical: rn.logical, Length: rn.length, Phys: BlockID(rn.start),
			})
			req.ViewSizes["snap-b"] = logicalCursor
		}
	}
	return req
}
