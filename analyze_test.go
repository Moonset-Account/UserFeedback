package adpcmseam_test

import (
	"reflect"
	"testing"

	"adpcmseam"
)

// storyRequest builds the hand-computed two-segment case used across tests:
//
//	segment 1: code 12 at start index 0, step=7 -> offset -7,
//	           start sample s in [-2,2] gives seam sample y=s-7 in [-9,-5],
//	           seam index = 0 + IndexDelta[12](=+2) = 2.
//	segment 2: code 4 at seam index 2, step table[2]=9 -> offset 9+(9>>3)=10,
//	           first post-seam sample x2 = y+10 in [1,5], index -> 4.
//
// Base corroboration: a seam witness (-7 ± 2 = [-9,-5]) and a post-seam
// witness (3 ± 2 = [1,5]).
func storyRequest() adpcmseam.Request {
	idx0 := 0
	return adpcmseam.Request{
		Rule:   adpcmseam.DefaultRule(),
		First:  adpcmseam.Segment{Name: "exhibit-A", Codes: []int{12}},
		Second: adpcmseam.Segment{Name: "exhibit-B", Codes: []int{4}},
		Start:  adpcmseam.StartSpec{SampleLo: -2, SampleHi: 2, Index: &idx0},
		Witnesses: []adpcmseam.Witness{
			{ID: "w-seam", At: adpcmseam.PositionAtSeam(1), Value: -7, Error: 2},
			{ID: "w-post-1", At: adpcmseam.PositionAfterSecondCode(1, 0), Value: 3, Error: 2},
		},
	}
}

func findRange(rep *adpcmseam.Report, index int, lo, hi int32) *adpcmseam.SeamRange {
	for i := range rep.Ranges {
		rg := &rep.Ranges[i]
		if rg.Index == index && rg.SampleLo == lo && rg.SampleHi == hi {
			return rg
		}
	}
	return nil
}

func TestAnalyzeHandComputedSeam(t *testing.T) {
	req := storyRequest()
	allCodes := append(append([]int{}, req.First.Codes...), req.Second.Codes...)
	rep, err := adpcmseam.Analyze(req)
	if err != nil {
		t.Fatal(err)
	}
	if !rep.Feasible() {
		t.Fatal("expected feasible seam")
	}
	if rep.SeamAt != 1 || rep.TotalCodes != 2 {
		t.Fatalf("timeline wrong: seamAt=%d total=%d", rep.SeamAt, rep.TotalCodes)
	}
	if len(rep.Ranges) != 1 {
		t.Fatalf("want exactly 1 range, got %+v", rep.Ranges)
	}
	rg := rep.Ranges[0]
	if rg.Index != 2 || rg.SampleLo != -9 || rg.SampleHi != -5 {
		t.Fatalf("seam range = index %d [%d,%d], want index 2 [-9,-5]", rg.Index, rg.SampleLo, rg.SampleHi)
	}
	if rg.Witness != (adpcmseam.StartState{Sample: -2, Index: 0}) {
		t.Fatalf("attached witness = %+v, want (-2,0)", rg.Witness)
	}
	if rg.Seam != (adpcmseam.State{Sample: -9, Index: 2}) {
		t.Fatalf("witness seam = %+v, want (-9,2)", rg.Seam)
	}
	if rg.StartLo != -2 || rg.StartHi != 2 {
		t.Fatalf("start interval = [%d,%d], want [-2,2]", rg.StartLo, rg.StartHi)
	}
	if got := rep.CountSeamStates(); got != 5 {
		t.Fatalf("concrete seam state count = %d, want 5", got)
	}

	// Every concrete seam point in the interval must be linked to a start
	// that replays both segments and satisfies every witness.
	visited := 0
	rep.EachSeamState(func(p adpcmseam.SeamPoint) bool {
		visited++
		if p.Start.Index != 0 {
			t.Errorf("start index = %d, want 0", p.Start.Index)
		}
		path, err := adpcmseam.Replay(rep.Rule, allCodes,
			adpcmseam.State{Sample: p.Start.Sample, Index: p.Start.Index})
		if err != nil {
			t.Errorf("replay failed: %v", err)
			return true
		}
		if path[rep.SeamAt] != p.Seam {
			t.Errorf("linked start %+v produces seam %+v, reported %+v", p.Start, path[rep.SeamAt], p.Seam)
		}
		if err := adpcmseam.VerifyWitnesses(path, rep.Witnesses); err != nil {
			t.Errorf("linked start does not satisfy witnesses: %v", err)
		}
		return true
	})
	if visited != 5 {
		t.Fatalf("EachSeamState visited %d points, want 5", visited)
	}

	// Direct pointwise lookup for the middle seam value -8 must find s=-1.
	st, ok := rep.WitnessForSeam(-8, 2)
	if !ok {
		t.Fatal("WitnessForSeam(-8,2) not found")
	}
	if st.Sample != -1 || st.Index != 0 {
		t.Fatalf("WitnessForSeam(-8,2) = %+v, want start sample -1 index 0", st)
	}
	if _, ok := rep.WitnessForSeam(100, 2); ok {
		t.Fatal("WitnessForSeam out-of-range sample unexpectedly found")
	}
}

func TestSaturationMergesManyStartingValues(t *testing.T) {
	r := adpcmseam.DefaultRule()

	// Wide start range at max index, positive code 4: every start in
	// [32700,32767] is pushed past the upper bound and saturates to 32767,
	// so 68 distinct starting samples merge into one seam state.
	idx := 88
	req := adpcmseam.Request{
		Rule:   r,
		First:  adpcmseam.Segment{Codes: []int{4}},
		Second: adpcmseam.Segment{Codes: []int{0}},
		Start:  adpcmseam.StartSpec{SampleLo: 32700, SampleHi: 32767, Index: &idx},
	}
	rep, err := adpcmseam.Analyze(req)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Ranges) != 1 {
		t.Fatalf("want 1 merged range, got %+v", rep.Ranges)
	}
	rg := rep.Ranges[0]
	if rg.Index != 88 || rg.SampleLo != 32767 || rg.SampleHi != 32767 {
		t.Fatalf("merged seam = index %d [%d,%d], want 88 [32767,32767]", rg.Index, rg.SampleLo, rg.SampleHi)
	}
	if rg.StartLo != 32700 || rg.StartHi != 32767 {
		t.Fatalf("feasible start interval lost: [%d,%d]", rg.StartLo, rg.StartHi)
	}
	// Independent replay confirms the merge for the whole range endpoints
	// and an interior value.
	for _, s := range []int32{32700, 32733, 32767} {
		path, err := adpcmseam.Replay(r, []int{4, 0}, adpcmseam.State{Sample: s, Index: 88})
		if err != nil {
			t.Fatal(err)
		}
		if path[1].Sample != 32767 || path[1].Index != 88 {
			t.Fatalf("start %d did not merge to saturated seam: %+v", s, path[1])
		}
	}
}

func TestDiscontinuousIntervalsPreservedWhenStartIndexUnknown(t *testing.T) {
	r := adpcmseam.DefaultRule()
	// Same first code 12 as the story, but the optional start index is
	// absent so all 89 indices are candidates. A very coarse seam witness
	// covers every trajectory (error band [-32768,768]).
	req := adpcmseam.Request{
		Rule:   r,
		First:  adpcmseam.Segment{Name: "A", Codes: []int{12}},
		Second: adpcmseam.Segment{Name: "B", Codes: []int{4}},
		Start:  adpcmseam.StartSpec{SampleLo: -2, SampleHi: 2},
		Witnesses: []adpcmseam.Witness{
			{ID: "w-coarse-seam", At: 1, Value: -16000, Error: 16768},
		},
	}
	rep, err := adpcmseam.Analyze(req)
	if err != nil {
		t.Fatal(err)
	}
	allCodes := append(append([]int{}, req.First.Codes...), req.Second.Codes...)
	if len(rep.Ranges) < 10 {
		t.Fatalf("expected many disjoint trajectory intervals, got %d ranges: %+v", len(rep.Ranges), rep.Ranges)
	}

	// Landmark 1: start index 0 -> seam index 2, sample interval [-9,-5].
	if rg := findRange(rep, 2, -9, -5); rg == nil {
		t.Errorf("missing landmark range index=2 [-9,-5]; ranges=%+v", rep.Ranges)
	}
	// Landmark 2: start index 86 maps to seam index 88 (86+2 truncated),
	// step 27086 gives interval [-30473,-30469].
	if rg := findRange(rep, 88, -30473, -30469); rg == nil {
		t.Errorf("missing landmark range index=88 [-30473,-30469]; ranges=%+v", rep.Ranges)
	}
	// Landmark 3: start indices 87/88 saturate to the lower bound, a
	// degenerate interval at index 88 sample -32768. It must stay a SEPARATE
	// range from the [-30473,-30469] piece (a real gap is preserved).
	sat := findRange(rep, 88, -32768, -32768)
	if sat == nil {
		t.Fatalf("missing saturated landmark range index=88 [-32768,-32768]; ranges=%+v", rep.Ranges)
	}
	var idx88 []adpcmseam.SeamRange
	for _, rg := range rep.Ranges {
		if rg.Index == 88 {
			idx88 = append(idx88, rg)
		}
	}
	if len(idx88) < 2 {
		t.Fatalf("index 88 should keep at least two disjoint intervals, got %+v", idx88)
	}
	for _, a := range idx88 {
		for _, b := range idx88 {
			if a == b {
				continue
			}
			if a.SampleLo <= b.SampleHi+1 && b.SampleLo <= a.SampleHi+1 {
				t.Errorf("disjoint intervals were merged: %+v vs %+v", a, b)
			}
		}
	}

	// Every enumerated concrete seam state across the whole report must get
	// a verified replayable start. Total points are bounded by 89*5 here.
	total := rep.CountSeamStates()
	if total > 600 {
		t.Fatalf("unexpectedly large enumeration: %d", total)
	}
	checked := int64(0)
	rep.EachSeamState(func(p adpcmseam.SeamPoint) bool {
		checked++
		path, err := adpcmseam.Replay(r, allCodes,
			adpcmseam.State{Sample: p.Start.Sample, Index: p.Start.Index})
		if err != nil {
			t.Errorf("replay error: %v", err)
			return true
		}
		if path[rep.SeamAt] != p.Seam {
			t.Errorf("mismatch: point %+v linked start %+v produced %+v", p.Seam, p.Start, path[rep.SeamAt])
		}
		if err := adpcmseam.VerifyWitnesses(path, rep.Witnesses); err != nil {
			t.Errorf("witness failure for %+v: %v", p, err)
		}
		return true
	})
	if checked != total {
		t.Fatalf("enumerated %d points but CountSeamStates=%d", checked, total)
	}

	// The saturated landmark point links to a saturated-trajectory start.
	st, ok := rep.WitnessForSeam(-32768, 88)
	if !ok {
		t.Fatal("no witness for saturated seam point")
	}
	if st.Index < 86 {
		t.Fatalf("saturated seam linked to unexpected start index %d", st.Index)
	}
}

func TestWitnessOrderDoesNotMatter(t *testing.T) {
	req := storyRequest()
	repOrdered, err := adpcmseam.Analyze(req)
	if err != nil {
		t.Fatal(err)
	}
	shuffled := req
	shuffled.Witnesses = []adpcmseam.Witness{req.Witnesses[1], req.Witnesses[0]}
	repShuffled, err := adpcmseam.Analyze(shuffled)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(repOrdered.Ranges, repShuffled.Ranges) {
		t.Fatalf("range results differ under witness reordering:\n%+v\nvs\n%+v", repOrdered.Ranges, repShuffled.Ranges)
	}
	if !reflect.DeepEqual(repOrdered.Trajectories, repShuffled.Trajectories) {
		t.Fatal("trajectory results differ under witness reordering")
	}
}

func TestAnalysisValidation(t *testing.T) {
	base := storyRequest()
	cases := []struct {
		name string
		mut  func(*adpcmseam.Request)
	}{
		{"code out of range", func(q *adpcmseam.Request) { q.First.Codes = []int{16} }},
		{"negative witness error", func(q *adpcmseam.Request) {
			q.Witnesses[0].Error = -1
		}},
		{"witness before timeline", func(q *adpcmseam.Request) {
			q.Witnesses[0].At = -1
		}},
		{"witness after timeline", func(q *adpcmseam.Request) {
			q.Witnesses[0].At = 99
		}},
		{"inverted start range", func(q *adpcmseam.Request) {
			q.Start.SampleLo, q.Start.SampleHi = 10, -10
		}},
		{"start sample outside bounds", func(q *adpcmseam.Request) {
			q.Start.SampleLo, q.Start.SampleHi = 32768, 40000
		}},
		{"start index outside bounds", func(q *adpcmseam.Request) {
			bad := 89
			q.Start.Index = &bad
		}},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			q := base
			c.mut(&q)
			if _, err := adpcmseam.Analyze(q); err == nil {
				t.Fatal("expected validation error, got nil")
			}
		})
	}
}

func TestEmptySegmentsAreHandled(t *testing.T) {
	r := adpcmseam.DefaultRule()
	idx := 3
	// Both segments empty: the seam is the initial state itself.
	req := adpcmseam.Request{
		Rule:   r,
		First:  adpcmseam.Segment{},
		Second: adpcmseam.Segment{},
		Start:  adpcmseam.StartSpec{SampleLo: -5, SampleHi: 5, Index: &idx},
		Witnesses: []adpcmseam.Witness{
			{ID: "w-start", At: 0, Value: 0, Error: 2},
		},
	}
	rep, err := adpcmseam.Analyze(req)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Ranges) != 1 {
		t.Fatalf("want one range, got %+v", rep.Ranges)
	}
	rg := rep.Ranges[0]
	if rg.Index != 3 || rg.SampleLo != -2 || rg.SampleHi != 2 {
		t.Fatalf("empty-segment seam = (%d,[%d,%d]), want (3,[-2,2])", rg.Index, rg.SampleLo, rg.SampleHi)
	}
}
