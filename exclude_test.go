package adpcmseam_test

import (
	"strings"
	"testing"

	"adpcmseam"
)

// TestNewContradictoryWitnessExcludesWholeSeam: the base story is feasible;
// a new post-seam witness claiming sample 100±1 at position 2 contradicts the
// only possible post-seam samples [1,5], so the entire seam [-9,-5] is ruled
// out and the new witness is named as the cause.
func TestNewContradictoryWitnessExcludesWholeSeam(t *testing.T) {
	base := storyRequest()
	added := []adpcmseam.Witness{
		{ID: "w-new-post", At: 2, Value: 100, Error: 1, Note: "新取得的接缝后旁证"},
	}
	after, ex, err := adpcmseam.ExplainAdditions(base, added)
	if err != nil {
		t.Fatal(err)
	}
	if after.Feasible() {
		t.Fatalf("expected no feasible seam after contradiction, got %+v", after.Ranges)
	}
	if len(ex.Removed) != 1 {
		t.Fatalf("want one removed piece [-9,-5], got %+v", ex.Removed)
	}
	ri := ex.Removed[0]
	if ri.Index != 2 || ri.Lo != -9 || ri.Hi != -5 {
		t.Fatalf("removed piece = index %d [%d,%d], want 2 [-9,-5]", ri.Index, ri.Lo, ri.Hi)
	}
	if len(ri.Causes) != 1 || ri.Causes[0].ID != "w-new-post" {
		t.Fatalf("causes = %+v, want w-new-post", ri.Causes)
	}
	if len(ri.CauseIDs) != 1 || ri.CauseIDs[0] != "w-new-post" {
		t.Fatalf("cause IDs = %v", ri.CauseIDs)
	}
	if ri.CombinedOnly {
		t.Fatal("single new witness should be the sole cause, not combined-only")
	}
	if !strings.Contains(ri.Detail, "w-new-post") || !strings.Contains(ri.Detail, "排除") {
		t.Fatalf("explanation detail does not name the witness and exclusion: %q", ri.Detail)
	}
	text := ex.Text()
	if !strings.Contains(text, "w-new-post") || !strings.Contains(text, "被排除/收缩的接缝片段 1 段") {
		t.Fatalf("Text() missing attribution summary:\n%s", text)
	}

	// Direct re-analysis with base+added must agree.
	full := base
	full.Witnesses = append(append([]adpcmseam.Witness{}, base.Witnesses...), added...)
	rep, err := adpcmseam.Analyze(full)
	if err != nil {
		t.Fatal(err)
	}
	if rep.Feasible() {
		t.Fatalf("direct analysis should be infeasible, got %+v", rep.Ranges)
	}
}

// TestExactWitnessShrinksSeamAndDiffReportsPieces: an exact new post-seam
// sample x2=2 forces y=-8 and s=-1, shrinking the seam interval from
// [-9,-5] to the single point [-8,-8]. DiffReports must expose the two
// removed pieces around the surviving point.
func TestExactWitnessShrinksSeamAndDiffReports(t *testing.T) {
	base := storyRequest()
	rep0, err := adpcmseam.Analyze(base)
	if err != nil {
		t.Fatal(err)
	}

	shrink := adpcmseam.Witness{ID: "w-exact-post", At: 2, Value: 2, Error: 0}
	stage1 := base
	stage1.Witnesses = append(append([]adpcmseam.Witness{}, base.Witnesses...), shrink)
	rep1, err := adpcmseam.Analyze(stage1)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep1.Ranges) != 1 || rep1.Ranges[0].SampleLo != -8 || rep1.Ranges[0].SampleHi != -8 {
		t.Fatalf("stage1 range = %+v, want single point -8", rep1.Ranges)
	}
	if rep1.Ranges[0].Witness != (adpcmseam.StartState{Sample: -1, Index: 0}) {
		t.Fatalf("stage1 witness = %+v, want start sample -1", rep1.Ranges[0].Witness)
	}

	diff := adpcmseam.DiffReports(rep0, rep1)
	if len(diff) != 2 {
		t.Fatalf("want two removed pieces [-9,-9] and [-7,-5], got %+v", diff)
	}
	pieces := map[[2]int32]bool{}
	for _, d := range diff {
		if d.Index != 2 {
			t.Errorf("removed index = %d want 2", d.Index)
		}
		pieces[[2]int32{d.Lo, d.Hi}] = true
	}
	if !pieces[[2]int32{-9, -9}] || !pieces[[2]int32{-7, -5}] {
		t.Fatalf("missing expected removed pieces: %+v", pieces)
	}
	if pieces[[2]int32{-8, -8}] {
		t.Fatal("surviving point -8 must not be reported removed")
	}

	// ExplainAdditions with both the shrinking witness and a later killing
	// witness attributes the final exclusion to the decisive killing witness
	// among the additions.
	kill := adpcmseam.Witness{ID: "w-kill", At: 2, Value: 100, Error: 0}
	after, ex, err := adpcmseam.ExplainAdditions(base, []adpcmseam.Witness{shrink, kill})
	if err != nil {
		t.Fatal(err)
	}
	if after.Feasible() {
		t.Fatal("combined stage should be infeasible")
	}
	if len(ex.Removed) != 1 {
		t.Fatalf("full removal should be one piece [-9,-5], got %+v", ex.Removed)
	}
	ri := ex.Removed[0]
	if ri.Lo != -9 || ri.Hi != -5 {
		t.Fatalf("removal piece = [%d,%d], want [-9,-5]", ri.Lo, ri.Hi)
	}
	if len(ri.Causes) != 1 || ri.Causes[0].ID != "w-kill" {
		t.Fatalf("decisive cause = %+v, want w-kill (shrink alone leaves -8 feasible)", ri.Causes)
	}
}

// TestCombinedEvidenceOnlyExclusion: two new witnesses at the same position
// demand disjoint exact samples; each alone is feasible, but together they
// empty the path. The explanation must flag CombinedOnly honestly.
func TestCombinedEvidenceOnlyExclusion(t *testing.T) {
	idx0 := 0
	base := adpcmseam.Request{
		Rule:   adpcmseam.DefaultRule(),
		First:  adpcmseam.Segment{Codes: []int{12}},
		Second: adpcmseam.Segment{Codes: []int{4}},
		Start:  adpcmseam.StartSpec{SampleLo: -2, SampleHi: 2, Index: &idx0},
		// No base witnesses: seam [-9,-5], post position 2 samples [1,5].
	}
	added := []adpcmseam.Witness{
		{ID: "w-a", At: 2, Value: 1, Error: 0}, // forces x2=1 -> seam -9 -> start -2
		{ID: "w-b", At: 2, Value: 5, Error: 0}, // forces x2=5 -> seam -5 -> start  2
	}
	after, ex, err := adpcmseam.ExplainAdditions(base, added)
	if err != nil {
		t.Fatal(err)
	}
	if after.Feasible() {
		t.Fatal("disjoint exact bands at same position must make the case infeasible")
	}
	if len(ex.Removed) != 1 {
		t.Fatalf("want one removed piece, got %+v", ex.Removed)
	}
	ri := ex.Removed[0]
	if ri.Lo != -9 || ri.Hi != -5 {
		t.Fatalf("removed = [%d,%d], want [-9,-5]", ri.Lo, ri.Hi)
	}
	if !ri.CombinedOnly || len(ri.Causes) != 0 {
		t.Fatalf("expected combined-only attribution, got causes=%+v combined=%v", ri.Causes, ri.CombinedOnly)
	}
	if !strings.Contains(ri.Detail, "多条新增旁证共同约束") {
		t.Fatalf("detail should describe combined interaction: %q", ri.Detail)
	}

	// Each witness alone must still be feasible (proving the interaction).
	for _, w := range added {
		single := base
		single.Witnesses = []adpcmseam.Witness{w}
		rep, err := adpcmseam.Analyze(single)
		if err != nil {
			t.Fatal(err)
		}
		if !rep.Feasible() {
			t.Fatalf("witness %s alone should remain feasible", w.ID)
		}
	}
}

// TestExplainAdditionsNoRemoval: adding a redundant coarse witness leaves all
// ranges intact and Text reports no exclusion.
func TestExplainAdditionsNoRemoval(t *testing.T) {
	base := storyRequest()
	added := []adpcmseam.Witness{{ID: "w-redundant", At: 0, Value: 0, Error: 100000}}
	after, ex, err := adpcmseam.ExplainAdditions(base, added)
	if err != nil {
		t.Fatal(err)
	}
	if len(after.Ranges) != 1 {
		t.Fatalf("coarse witness should not change ranges, got %+v", after.Ranges)
	}
	if len(ex.Removed) != 0 {
		t.Fatalf("expected no removals, got %+v", ex.Removed)
	}
	if !strings.Contains(ex.Text(), "没有任何原本可行的接缝区间") {
		t.Fatalf("unexpected text: %s", ex.Text())
	}
}
