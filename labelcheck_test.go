package labelcheck

import (
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"reflect"
	"strings"
	"testing"
)

func ratios(vs ...float64) *RatioSpec { return &RatioSpec{Ratios: vs} }

func ch(lo, hi [NumAxes]float64) *Channel {
	return &Channel{Low: lo, High: hi}
}

func exact(v [NumAxes]float64) *Channel {
	return &Channel{Low: v, High: v}
}

func baseColours() map[string][NumAxes]float64 {
	return map[string][NumAxes]float64{
		"black":  {0, 0, 0},
		"grey":   {0.5, 0.5, 0.5},
		"white":  {1, 1, 1},
		"red":    {1, 0, 0},
		"green":  {0, 1, 0},
		"blue":   {0, 0, 1},
		"purple": {0.5, 0, 0.5},
	}
}

func identityTransform() Transform {
	return Transform{ID: "identity", Kind: KindChannelScale, Scaling: [3]float64{1, 1, 1}}
}

// ---- interior sampling -----------------------------------------------------

func TestInteriorExactMatch(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "grey", "white"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Inside, Channel: exact([3]float64{0, 0, 0})},
			{Ord: 1, Kind: Inside, Channel: exact([3]float64{0.5, 0.5, 0.5})},
			{Ord: 2, Kind: Inside, Channel: exact([3]float64{1, 1, 1})},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if got := rep.ViableLabels(); !reflect.DeepEqual(got, []int{0}) {
		t.Fatalf("viable labels = %v, want [0]", got)
	}
	if len(rep.Runs) != 1 {
		t.Fatalf("runs = %d, want 1", len(rep.Runs))
	}
	for _, e := range rep.Runs[0].Evidence {
		if !e.Pinned {
			t.Errorf("interior sample %d not pinned", e.Index)
		}
	}
	if len(rep.Undetermined) != 0 {
		t.Errorf("unexpected undetermined bands: %+v", rep.Undetermined)
	}
}

func TestInteriorInsideIntervalRange(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"grey", "grey"}}},
		},
		Transforms: []Transform{{ID: "id", Kind: KindChannelScale, Scaling: [3]float64{1, 1, 1}, Epsilon: 1e-6}},
		Samples: []Sample{
			{Ord: 0, Kind: Inside, Channel: ch([3]float64{0.4999, 0.5, 0.5}, [3]float64{0.5, 0.5001, 0.5})},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 {
		t.Fatalf("runs=%d, want 1", len(rep.Runs))
	}
}

func TestInteriorMismatchRejectsLabel(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"red", "green"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Inside, Channel: exact([3]float64{1, 0, 0})},
			{Ord: 1, Kind: Inside, Channel: exact([3]float64{0, 0, 1})}, // label has green
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 0 {
		t.Fatalf("expected no viable run, got %+v", rep.Runs)
	}
	if got := rep.ViableLabels(); len(got) != 0 {
		t.Fatalf("viable = %v, want empty", got)
	}
}

// ---- calibration -----------------------------------------------------------

func TestCalibrationFiltersTransform(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"white"}}},
		},
		Transforms: []Transform{
			identityTransform(),
			{ID: "half", Kind: KindChannelScale, Scaling: [3]float64{0.5, 0.5, 0.5}},
		},
		Calibrations: []Swatch{
			{ID: "cal", Ref: [3]float64{1, 1, 1}, Obs: *exact([3]float64{0.5, 0.5, 0.5})},
		},
		Samples: []Sample{{Ord: 0, Kind: Inside, Channel: exact([3]float64{0.5, 0.5, 0.5})}},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 || rep.Runs[0].Transform != "half" {
		t.Fatalf("runs=%+v, want only half", rep.Runs)
	}
}

func TestCalibrationMustExplainEverySwatch(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"white"}}},
		},
		Transforms: []Transform{identityTransform()},
		Calibrations: []Swatch{
			{Ref: [3]float64{1, 1, 1}, Obs: *exact([3]float64{1, 1, 1})},
			{Ref: [3]float64{1, 1, 1}, Obs: *exact([3]float64{0, 0, 0})},
		},
		Samples: []Sample{{Ord: 0, Kind: Inside, Channel: exact([3]float64{1, 1, 1})}},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 0 {
		t.Fatalf("identity should fail the second swatch; runs=%+v", rep.Runs)
	}
}

// ---- boundary mixing -------------------------------------------------------

func TestBoundaryPinnedRatio(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "white"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Inside, Channel: exact([3]float64{0, 0, 0})},
			// r=0.25 leading-band fraction => 0.25*black + 0.75*white = 0.75.
			{Ord: 0, Kind: Boundary, Channel: exact([3]float64{0.75, 0.75, 0.75}), Spec: ratios(0.25)},
			{Ord: 1, Kind: Inside, Channel: exact([3]float64{1, 1, 1})},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 {
		t.Fatalf("runs = %d", len(rep.Runs))
	}
	e := rep.Runs[0].Evidence[1]
	if !e.Pinned || e.MixRatio != 0.25 {
		t.Fatalf("boundary evidence = %+v, want pinned r=0.25", e)
	}
	if n := rep.Runs[0].AmbiguousBoundaries; n != 0 {
		t.Fatalf("ambiguous boundaries = %d, want 0", n)
	}
}

func TestBoundaryAcceptsManyFiniteRatios(t *testing.T) {
	// The ratio set admits 0.25 and 0.75 and the measured interval spans both
	// predictions. Both must be reported and both bands recorded as mixed.
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "white"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Boundary, Channel: ch([3]float64{0.25, 0.25, 0.25}, [3]float64{0.75, 0.75, 0.75}), Spec: ratios(0.25, 0.75)},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 {
		t.Fatalf("runs = %d", len(rep.Runs))
	}
	e := rep.Runs[0].Evidence[0]
	if e.Pinned {
		t.Fatalf("expected unpinned, got %+v", e)
	}
	if !reflect.DeepEqual(e.MixRatios, []float64{0.25, 0.75}) {
		t.Fatalf("mix ratios = %v", e.MixRatios)
	}
	if len(rep.Undetermined) != 2 {
		t.Fatalf("undetermined = %+v, want 2 mixed bands", rep.Undetermined)
	}
	for _, f := range rep.Undetermined {
		if f.Status != Mixed {
			t.Errorf("band %d status %q, want mixed", f.Band, f.Status)
		}
	}
}

func TestBoundaryRatioOutsideFiniteSetRejects(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "white"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Boundary, Channel: exact([3]float64{0.5, 0.5, 0.5}), Spec: ratios(0.25)},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 0 {
		t.Fatalf("runs = %+v, want none", rep.Runs)
	}
}

func TestBoundaryUsesGlobalTransform(t *testing.T) {
	// A boundary mix must be faded by the same transform as calibration.
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "white"}}},
		},
		Transforms: []Transform{{ID: "half", Kind: KindChannelScale, Scaling: [3]float64{0.5, 0.5, 0.5}}},
		Calibrations: []Swatch{
			{Ref: [3]float64{1, 1, 1}, Obs: *exact([3]float64{0.5, 0.5, 0.5})},
		},
		Samples: []Sample{
			{Ord: 0, Kind: Boundary, Channel: exact([3]float64{0.25, 0.25, 0.25}), Spec: ratios(0.5)},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 {
		t.Fatalf("runs=%+v", rep.Runs)
	}
	e := rep.Runs[0].Evidence[0]
	want := [3]float64{0.25, 0.25, 0.25}
	if e.Predicted != want {
		t.Fatalf("predicted = %v, want %v", e.Predicted, want)
	}
}

// ---- transform coupling & multiple labels ----------------------------------

func TestSingleTransformMustExplainWholeScan(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: map[string][NumAxes]float64{
				"dark":  {0, 0, 0},
				"light": {1, 1, 1},
			},
			Labels: []Label{
				{Bands: []string{"dark"}},
				{Bands: []string{"light"}},
			},
		},
		Transforms: []Transform{
			{ID: "tA", Kind: KindChannelScale, Scaling: [3]float64{1, 1, 1}},
			{ID: "tB", Kind: KindChannelScale, Scaling: [3]float64{1, 1, 1}, Offset: [3]float64{1, 1, 1}},
		},
		Samples: []Sample{
			{Ord: 0, Kind: Inside, Channel: exact([3]float64{1, 1, 1})},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	// tA: dark->0 no, light->1 yes. tB: dark->1 yes, light->2 no.
	if len(rep.Runs) != 2 {
		t.Fatalf("runs = %v, want 2", rep.Runs)
	}
	seen := map[int]string{}
	for _, r := range rep.Runs {
		if _, ok := seen[r.LabelIndex]; ok {
			t.Fatalf("label %d appeared twice", r.LabelIndex)
		}
		seen[r.LabelIndex] = r.Transform
	}
	if seen[0] != "tB" || seen[1] != "tA" {
		t.Fatalf("pairing = %v, want label0/tB label1/tA", seen)
	}
}

func TestTwoLabelsBothViable(t *testing.T) {
	// label0 = red,green and label1 = purple,white; the measured intervals are
	// wide enough that both sequences fit under identity.
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels: []Label{
				{Bands: []string{"red", "green"}},
				{Bands: []string{"purple", "white"}},
			},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Inside, Channel: ch([3]float64{0.5, 0, 0}, [3]float64{1, 0.1, 0.5})},
			{Ord: 1, Kind: Inside, Channel: ch([3]float64{0, 0.9, 0}, [3]float64{1, 1, 1})},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	got := rep.ViableLabels()
	if !reflect.DeepEqual(got, []int{0, 1}) {
		t.Fatalf("viable = %v, want [0 1]", got)
	}
}

// ---- forward-only ----------------------------------------------------------

func TestForwardOrderRejected(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "white"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 1, Kind: Inside, Channel: exact([3]float64{1, 1, 1})},
			{Ord: 0, Kind: Inside, Channel: exact([3]float64{0, 0, 0})},
		},
	}
	if _, err := Solve(p); err == nil {
		t.Fatal("expected forward-order error")
	}
}

func TestForwardOrderEqualOrdinalsAllowed(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "black"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Inside, Channel: exact([3]float64{0, 0, 0})},
			{Ord: 0, Kind: Inside, Channel: exact([3]float64{0, 0, 0})},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 {
		t.Fatalf("runs=%+v", rep.Runs)
	}
}

// ---- unobserved bands ------------------------------------------------------

func TestUnobservedBandReported(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "white", "grey"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Inside, Channel: exact([3]float64{0, 0, 0})},
			{Ord: 1, Kind: Inside, Channel: exact([3]float64{1, 1, 1})},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 {
		t.Fatalf("runs=%+v", rep.Runs)
	}
	if len(rep.Undetermined) != 1 || rep.Undetermined[0].Band != 2 || rep.Undetermined[0].Status != Unobserved {
		t.Fatalf("undetermined = %+v, want band2 unobserved", rep.Undetermined)
	}
}

func TestBandReachedOnlyByBoundary(t *testing.T) {
	// Band 1 is touched only by the boundary sample and the ratio is pinned,
	// so it is determined, not unobserved.
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "white"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Boundary, Channel: exact([3]float64{0.5, 0.5, 0.5}), Spec: ratios(0.5)},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 {
		t.Fatalf("runs=%+v", rep.Runs)
	}
	if len(rep.Undetermined) != 0 {
		t.Fatalf("undetermined=%+v, want none", rep.Undetermined)
	}
}

// ---- validation ------------------------------------------------------------

func TestValidateErrors(t *testing.T) {
	cases := map[string]*Problem{
		"empty labels": {
			Candidates: &CandidateSeq{Colours: baseColours()},
			Transforms: []Transform{identityTransform()},
		},
		"no transforms": {
			Candidates: &CandidateSeq{Colours: baseColours(), Labels: []Label{{Bands: []string{"black"}}}},
		},
		"unknown colour": {
			Candidates: &CandidateSeq{Colours: baseColours(), Labels: []Label{{Bands: []string{"chartreuse"}}}},
			Transforms: []Transform{identityTransform()},
		},
		"reversed channel": {
			Candidates: &CandidateSeq{Colours: baseColours(), Labels: []Label{{Bands: []string{"black"}}}},
			Transforms: []Transform{identityTransform()},
			Samples:    []Sample{{Ord: 0, Kind: Inside, Channel: &Channel{Low: [3]float64{1, 0, 0}, High: [3]float64{0, 0, 0}}}},
		},
		"boundary without spec": {
			Candidates: &CandidateSeq{Colours: baseColours(), Labels: []Label{{Bands: []string{"black", "white"}}}},
			Transforms: []Transform{identityTransform()},
			Samples:    []Sample{{Ord: 0, Kind: Boundary, Channel: exact([3]float64{0.5, 0.5, 0.5})}},
		},
		"bad transform kind": {
			Candidates: &CandidateSeq{Colours: baseColours(), Labels: []Label{{Bands: []string{"black"}}}},
			Transforms: []Transform{{ID: "x", Kind: "warp"}},
		},
	}
	for name, p := range cases {
		if err := p.Validate(); err == nil {
			t.Errorf("%s: expected validation error", name)
		}
	}
}

func TestNilProblem(t *testing.T) {
	if _, err := Solve(nil); err == nil {
		t.Fatal("expected error for nil problem")
	}
}

func TestErrEmptyInputSentinel(t *testing.T) {
	p := &Problem{Candidates: &CandidateSeq{Colours: baseColours()}, Transforms: []Transform{identityTransform()}}
	_, err := Solve(p)
	if !errors.Is(err, ErrEmptyInput) {
		t.Fatalf("err = %v, want ErrEmptyInput", err)
	}
}

// ---- JSON surface -----------------------------------------------------------

func TestProblemFromJSONRoundTrip(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "white"}, Supplier: "S1"}},
		},
		Transforms: []Transform{identityTransform()},
		Calibrations: []Swatch{
			{ID: "front", Ref: [3]float64{1, 1, 1}, Obs: *exact([3]float64{1, 1, 1})},
		},
		Samples: []Sample{
			{ID: "s0", Ord: 0, Kind: Inside, Channel: exact([3]float64{0, 0, 0})},
			{ID: "s1", Ord: 0, Kind: Boundary, Channel: exact([3]float64{0.5, 0.5, 0.5}), Spec: ratios(0.5)},
			{ID: "s2", Ord: 1, Kind: Inside, Channel: exact([3]float64{1, 1, 1})},
		},
	}
	data, err := json.Marshal(p)
	if err != nil {
		t.Fatal(err)
	}
	back, err := ProblemFromJSON(data)
	if err != nil {
		t.Fatal(err)
	}
	rep, err := Solve(back)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 || rep.Runs[0].Evidence[1].MixRatio != 0.5 {
		t.Fatalf("run = %+v", rep.Runs)
	}
}

func TestProblemFromJSONRejectsUnknownField(t *testing.T) {
	_, err := ProblemFromJSON([]byte(`{"candidates":{"colours":{},"labels":[{"bands":["x"]}]},"transforms":[],"samples":[],"bogus":1}`))
	if err == nil {
		t.Fatal("expected unknown field rejection")
	}
}

func TestInteriorPinnedBandNotFlaggedMixed(t *testing.T) {
	// Band 0 has an interior sample, so its colour is pinned. An ambiguous
	// boundary at 0/1 must flag band 1 only, not override band 0.
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "white"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Inside, Channel: exact([3]float64{0, 0, 0})},
			{Ord: 0, Kind: Boundary, Channel: ch([3]float64{0.25, 0.25, 0.25}, [3]float64{0.75, 0.75, 0.75}), Spec: ratios(0.25, 0.75)},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 {
		t.Fatalf("runs=%+v", rep.Runs)
	}
	if len(rep.Undetermined) != 1 || rep.Undetermined[0].Band != 1 || rep.Undetermined[0].Status != Mixed {
		t.Fatalf("undetermined=%+v, want only band1 mixed", rep.Undetermined)
	}
}

// ---- CLI / library Main ------------------------------------------------------

func TestMainReadsFixture(t *testing.T) {
	path := "testdata/example.json"
	if _, err := os.ReadFile(path); err != nil {
		t.Skipf("fixture %s not available: %v", path, err)
	}
	var out, errb bytes.Buffer
	code := Main([]string{path}, &out, &errb)
	if code != 0 {
		t.Fatalf("Main exit %d, stderr=%s", code, errb.String())
	}
	got := out.String()
	for _, want := range []string{"viable label", "label 0", "transform"} {
		if !strings.Contains(got, want) {
			t.Errorf("output missing %q:\n%s", want, got)
		}
	}
}

func TestMainRejectsBadArgs(t *testing.T) {
	var out, errb bytes.Buffer
	if code := Main(nil, &out, &errb); code != 2 {
		t.Fatalf("no-arg exit = %d, want 2", code)
	}
	if code := Main([]string{"a.json", "b.json"}, &out, &errb); code != 2 {
		t.Fatalf("two-path exit = %d, want 2", code)
	}
}

func TestMainJSONOutput(t *testing.T) {
	path := "testdata/example.json"
	if _, err := os.ReadFile(path); err != nil {
		t.Skipf("fixture %s not available: %v", path, err)
	}
	var out, errb bytes.Buffer
	if code := Main([]string{"-json", path}, &out, &errb); code != 0 {
		t.Fatalf("exit %d, stderr=%s", code, errb.String())
	}
	var rep Report
	if err := json.Unmarshal(out.Bytes(), &rep); err != nil {
		t.Fatalf("json output not decodable: %v\n%s", err, out.String())
	}
	// The fixture is built for label 0 under identity.
	if len(rep.Runs) != 1 || rep.Runs[0].LabelIndex != 0 || rep.Runs[0].Transform != "identity" {
		t.Fatalf("runs = %+v", rep.Runs)
	}
}

func TestMainMissingFile(t *testing.T) {
	var out, errb bytes.Buffer
	if code := Main([]string{"/nonexistent-problem.json"}, &out, &errb); code != 3 {
		t.Fatalf("missing file exit = %d, want 3", code)
	}
}

// TestMainOutputSnapshot prints the exact CLI output for the fixture so the
// README can quote measured evidence rather than a remembered sample.
func TestMainOutputSnapshot(t *testing.T) {
	path := "testdata/example.json"
	if _, err := os.ReadFile(path); err != nil {
		t.Skipf("fixture %s not available: %v", path, err)
	}
	var out, errb bytes.Buffer
	if code := Main([]string{path}, &out, &errb); code != 0 {
		t.Fatalf("exit %d, stderr=%s", code, errb.String())
	}
	t.Logf("CLI output for %s:\n%s", path, out.String())
}

// ---- matrix transforms -----------------------------------------------------

func TestMatrixTransformExact(t *testing.T) {
	// Channel-rotation matrix: [R,G,B] -> [G,B,R].
	rot := &[3][3]float64{
		{0, 1, 0},
		{0, 0, 1},
		{1, 0, 0},
	}
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"red"}}},
		},
		Transforms: []Transform{{ID: "rot", Kind: KindMatrix, Matrix: rot}},
		Calibrations: []Swatch{
			{Ref: [3]float64{1, 0, 0}, Obs: *exact([3]float64{0, 0, 1})},
		},
		Samples: []Sample{
			// red -> rotated = [0,0,1].
			{Ord: 0, Kind: Inside, Channel: exact([3]float64{0, 0, 1})},
		},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 1 || rep.Runs[0].Transform != "rot" {
		t.Fatalf("runs=%+v", rep.Runs)
	}
	e := rep.Runs[0].Evidence[0]
	if e.Predicted != ([3]float64{0, 0, 1}) {
		t.Fatalf("predicted = %v", e.Predicted)
	}
}

func TestMatrixFailsCalibrationRejected(t *testing.T) {
	rot := &[3][3]float64{
		{0, 1, 0}, {0, 0, 1}, {1, 0, 0},
	}
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"red"}}},
		},
		Transforms: []Transform{{ID: "rot", Kind: KindMatrix, Matrix: rot}},
		Calibrations: []Swatch{
			// ref green -> should be [0,0,1], but observed identity.
			{Ref: [3]float64{0, 1, 0}, Obs: *exact([3]float64{0, 1, 0})},
		},
		Samples: []Sample{{Ord: 0, Kind: Inside, Channel: exact([3]float64{0, 0, 1})}},
	}
	rep, err := Solve(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep.Runs) != 0 {
		t.Fatalf("matrix should fail calibration; runs=%+v", rep.Runs)
	}
}

// ---- ratio-set edge cases --------------------------------------------------

func TestEmptyRatioSetRejected(t *testing.T) {
	p := &Problem{
		Candidates: &CandidateSeq{
			Colours: baseColours(),
			Labels:  []Label{{Bands: []string{"black", "white"}}},
		},
		Transforms: []Transform{identityTransform()},
		Samples: []Sample{
			{Ord: 0, Kind: Boundary, Channel: exact([3]float64{0.5, 0.5, 0.5}), Spec: &RatioSpec{}},
		},
	}
	if err := p.Validate(); err == nil {
		t.Fatal("empty ratio set should be rejected")
	}
}

func TestRatioOutsideUnitRejected(t *testing.T) {
	if _, err := (RatioSpec{Ratios: []float64{1.5}}).Resolve(); err == nil {
		t.Fatal("ratio 1.5 should be rejected")
	}
	if _, err := (RatioSpec{Ratios: []float64{-0.1}}).Resolve(); err == nil {
		t.Fatal("ratio -0.1 should be rejected")
	}
}

func TestRatioDuplicatesDeduped(t *testing.T) {
	rs, err := (RatioSpec{Ratios: []float64{0.5, 0.25, 0.5}}).Resolve()
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(rs, []float64{0.25, 0.5}) {
		t.Fatalf("resolved = %v", rs)
	}
}
