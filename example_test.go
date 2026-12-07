package subtitleaudit_test

import (
	"fmt"

	sa "subtitleaudit"
)

// ExampleReview_repeatedLineTie demonstrates the public review API on the
// repeated-line tie: two identical proofs both carry the same dialogue, so
// two zero-switch optimal backtracks are retained and the shared frame
// interval is reported as mixed in the cross-optimal consensus.
func ExampleReview_repeatedLineTie() {
	opts := sa.DefaultOptions()
	proofA := &sa.Script{Name: "校样甲", Cues: []sa.Cue{
		{No: 11, Text: "我们走吧", StartFrame: 10, EndFrame: 20},
		{No: 12, Text: "明天再说", StartFrame: 20, EndFrame: 30},
	}}
	proofB := &sa.Script{Name: "校样乙", Cues: []sa.Cue{
		{No: 21, Text: "我们走吧", StartFrame: 10, EndFrame: 20},
		{No: 22, Text: "明天再说", StartFrame: 20, EndFrame: 30},
	}}
	final := &sa.Script{Name: "最终放映稿", Cues: []sa.Cue{
		{No: 1, Text: "我们走吧", StartFrame: 10, EndFrame: 20},
		{No: 2, Text: "明天再说", StartFrame: 20, EndFrame: 30},
	}}

	report, err := sa.Review(sa.ReviewRequest{
		ProofA: proofA, ProofB: proofB, Final: final, Options: opts,
	})
	if err != nil {
		fmt.Println("error:", err)
		return
	}
	r := report.Result
	fmt.Println("optimal cost:", r.OptimalCost)
	fmt.Println("retained backtracks:", len(r.Alternatives))
	for _, run := range r.AmbiguousRuns {
		fmt.Printf("mixed frames: [%d,%d)\n", run.Start, run.End)
	}
	for _, exp := range r.Alternatives {
		fmt.Printf("backtrack sources: %s,%s\n", cueSource(exp, 0), cueSource(exp, 1))
	}
	// Output:
	// optimal cost: 0
	// retained backtracks: 2
	// mixed frames: [10,30)
	// backtrack sources: proof-a,proof-a
	// backtrack sources: proof-b,proof-b
}
