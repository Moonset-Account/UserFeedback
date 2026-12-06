package blockshrink_test

import (
	"errors"
	"fmt"

	"blockshrink"
)

// ExampleNewPlan shows the core workflow: plan a tail shrink for a shared
// snapshot run, replay it phase by phase (here via RunAll) and verify all
// logical reads.
func ExampleNewPlan() {
	req := blockshrink.Request{
		TotalBlocks:  16,
		PrefixLength: 10, // retain [0,10); tail [10,16) is decommissioned
		BlockSize:    16,
		Seed:         1,
		Segments: []blockshrink.Segment{
			{View: "vol", Logical: 0, Length: 4, Phys: 12},
			{View: "snap-a", Logical: 0, Length: 4, Phys: 12}, // shares the same run
		},
		ViewSizes: map[string]int64{"vol": 4, "snap-a": 4},
	}

	plan, err := blockshrink.NewPlan(req)
	if err != nil {
		panic(err)
	}
	rp, err := blockshrink.NewReplayer(req, plan)
	if err != nil {
		panic(err)
	}
	rep, err := rp.RunAll()
	if err != nil {
		panic(err)
	}

	st := plan.Steps[0]
	fmt.Printf("steps=%d verified=%v blockChecks=%d\n", len(plan.Steps), rep.OK, rep.BlockChecks)
	fmt.Printf("move %s -> %s reclaim=%s switchRefs=%d copyCount=%d\n",
		st.Src, st.Dst, st.Reclaim[0], len(st.Switch), rp.CopyCount())
	// Output:
	// steps=1 verified=true blockChecks=8
	// move [12,16) -> [0,4) reclaim=[12,16) switchRefs=2 copyCount=1
}

// ExampleNewPlan_fixedInTail shows the explicit diagnostic for the case where
// aggregate space is sufficient but pinned metadata sits in the tail.
func ExampleNewPlan_fixedInTail() {
	req := blockshrink.Request{
		TotalBlocks:  16,
		PrefixLength: 10,
		BlockSize:    16,
		Fixed:        []blockshrink.BlockID{15},
		Segments: []blockshrink.Segment{
			{View: "vol", Logical: 0, Length: 2, Phys: 0},
		},
	}
	_, err := blockshrink.NewPlan(req)
	var pe *blockshrink.PlanError
	if errors.As(err, &pe) {
		fmt.Println(pe.Code, pe.FixedTail)
	}
	// Output:
	// fixed_block_in_tail [15]
}

// ExampleReplayer_RunUntil shows interrupting at the two switch phases of any
// step and verifying every logical read at the pause point.
func ExampleReplayer_RunUntil() {
	req := blockshrink.Request{
		TotalBlocks:   12,
		PrefixLength:  10,
		TransitBlocks: 2,
		BlockSize:     16,
		Segments: []blockshrink.Segment{
			{View: "vol", Logical: 0, Length: 2, Phys: 0},
			{View: "vol", Logical: 2, Length: 2, Phys: 3},
			{View: "vol", Logical: 4, Length: 2, Phys: 6},
			{View: "vol", Logical: 6, Length: 2, Phys: 9},
		},
		ViewSizes: map[string]int64{"vol": 8},
	}
	plan, err := blockshrink.NewPlan(req)
	if err != nil {
		panic(err)
	}

	for _, phase := range []blockshrink.Phase{blockshrink.PhaseAfterCopy, blockshrink.PhaseAfterCommit} {
		rp, err := blockshrink.NewReplayer(req, plan)
		if err != nil {
			panic(err)
		}
		rep, err := rp.RunUntil(0, phase)
		if err != nil {
			panic(err)
		}
		fmt.Printf("phase=%s ok=%v checks=%d\n", phase, rep.OK, rep.BlockChecks)
	}
	// Output:
	// phase=after_copy_before_switch ok=true checks=8
	// phase=after_switch ok=true checks=8
}
