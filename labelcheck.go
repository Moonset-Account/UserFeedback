// Package labelcheck implements a deterministic reviser for the printed colour
// labels of archived specimens.
//
// A label is a candidate colour sequence. A fade transform is one of the
// possibly-degraded colour mappings the instrument has measured. Swatches are
// field calibration patches with known pre-fade reference colours. Samples are
// three-channel measurement intervals taken band by band as the scanner head
// travels forward along the band. A sample may sit in the pure interior of one
// band or across a single boundary, where the observed colour is a finite
// mixture of the two adjacent bands.
//
// A label is viable only when one transform simultaneously explains every
// calibration swatch and every sample of the whole scan, with forward-only head
// motion. Every surviving label is reported with one concrete traversal and its
// mix-ratio evidence. Band positions whose colour the current evidence cannot
// pin down are listed explicitly rather than guessed.
package labelcheck

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"sort"
	"strings"
)

// Axis identifies one of the three measured channels.
type Axis int

const (
	// AxisR is the first channel.
	AxisR Axis = iota
	// AxisG is the second channel.
	AxisG
	// AxisB is the third channel.
	AxisB
)

// NumAxes is the fixed channel count of the model.
const NumAxes = 3

// Sample kinds.
const (
	// Inside names a sample taken from the pure interior of one band.
	Inside = "inside"
	// Boundary names a sample spanning the border between bands Ord and
	// Ord+1 of the label under test.
	Boundary = "boundary"
)

// Label is one candidate colour sequence in printed order. Its band names are
// resolved through the CandidateSeq that owns it.
type Label struct {
	Bands    []string `json:"bands"`
	Supplier string   `json:"supplier,omitempty"`
}

// CandidateSeq is the set of candidate labels produced at print time.
type CandidateSeq struct {
	Colours map[string][NumAxes]float64 `json:"colours"`
	Labels  []Label                     `json:"labels"`
}

// TransformKind discriminates the supported fade models.
type TransformKind string

const (
	// KindMatrix applies out = M*in (row-major 3x3).
	KindMatrix TransformKind = "matrix"
	// KindChannelScale applies out = scale*in + offset independently per
	// channel. A zero scaling with a matching offset is total channel loss.
	KindChannelScale TransformKind = "channel_scale"
)

// Transform is one measured possible fade transformation.
//
// Matrix is row-major 3x3 and used only by KindMatrix. Scaling and Offset are
// per-channel and used only by KindChannelScale. Epsilon is the absolute
// tolerance allowed when matching a predicted value to a measured interval;
// it defaults to 1e-9.
type Transform struct {
	ID      string           `json:"id"`
	Kind    TransformKind    `json:"kind"`
	Matrix  *[3][3]float64   `json:"matrix,omitempty"`
	Scaling [NumAxes]float64 `json:"scaling,omitempty"`
	Offset  [NumAxes]float64 `json:"offset,omitempty"`
	Epsilon float64          `json:"epsilon,omitempty"`
}

func (t *Transform) epsilon() float64 {
	if t.Epsilon <= 0 {
		return 1e-9
	}
	return t.Epsilon
}

// Channel is a measured three-channel interval, one closed interval per axis.
// Low must be <= High and both must be finite; values are non-negative in a
// validated problem.
type Channel struct {
	Low  [NumAxes]float64 `json:"low"`
	High [NumAxes]float64 `json:"high"`
}

// RatioSpec declares the finite set of mixture ratios a boundary sample may
// take. Ratio is the fraction contributed by the leading band Ord; the
// trailing band Ord+1 contributes 1-Ratio. Ratios must be an explicit finite
// set; it is required for every boundary sample.
type RatioSpec struct {
	Ratios []float64 `json:"ratios"`
}

// Resolve returns the finite ratio set this spec admits. Duplicates are
// removed and the result is sorted ascending. An empty set is an error: a
// boundary sample must name at least one admissible ratio.
func (s RatioSpec) Resolve() ([]float64, error) {
	if len(s.Ratios) == 0 {
		return nil, fmt.Errorf("ratio spec has no ratios")
	}
	out := make([]float64, 0, len(s.Ratios))
	for _, r := range s.Ratios {
		if r < 0 || r > 1 {
			return nil, fmt.Errorf("ratio %v outside [0,1]", r)
		}
		out = append(out, r)
	}
	sort.Float64s(out)
	out = dedupFloat(out)
	return out, nil
}

func dedupFloat(in []float64) []float64 {
	if len(in) == 0 {
		return in
	}
	out := in[:1]
	for _, v := range in[1:] {
		if v != out[len(out)-1] {
			out = append(out, v)
		}
	}
	return out
}

// Sample is one measurement point.
//
// Ord is the 0-based position along the band. For Inside, Ord names the band.
// For Boundary, Ord names the leading band: the sample covers bands Ord and
// Ord+1. Channel is the measured interval; Spec is required for Boundary and
// ignored for Inside.
type Sample struct {
	Ord     int        `json:"ord"`
	Kind    string     `json:"kind"`
	Channel *Channel   `json:"channel"`
	Spec    *RatioSpec `json:"spec,omitempty"`
	ID      string     `json:"id,omitempty"`
}

// Swatch is one field calibration patch. Ref is the reference colour before
// fading; Obs is the observed interval after fading.
type Swatch struct {
	ID  string           `json:"id,omitempty"`
	Ref [NumAxes]float64 `json:"ref"`
	Obs Channel          `json:"obs"`
}

// Problem is a complete reviser input.
type Problem struct {
	Candidates   *CandidateSeq `json:"candidates"`
	Transforms   []Transform   `json:"transforms"`
	Calibrations []Swatch      `json:"calibrations,omitempty"`
	Samples      []Sample      `json:"samples"`
}

// SampleEv is the evidence recorded for one sample within a surviving Run.
//
// For a Boundary sample, MixRatios lists every admitted ratio that explains the
// sample; MixRatio is the first (smallest) one and is the traversal witness.
// Pinned is true when exactly one admitted ratio explains the sample.
type SampleEv struct {
	Index     int                 `json:"index"`
	ID        string              `json:"id,omitempty"`
	Kind      string              `json:"kind"`
	Ord       int                 `json:"ord"`
	Colours   []string            `json:"colours"`
	MixRatio  float64             `json:"mixRatio"`
	MixRatios []float64           `json:"mixRatios,omitempty"`
	Pinned    bool                `json:"pinned"`
	Predicted [NumAxes]float64    `json:"predicted"`
	Channel   [NumAxes][2]float64 `json:"channel"`
}

// Run is one traversed label under one transform.
type Run struct {
	LabelIndex int        `json:"labelIndex"`
	Label      Label      `json:"label"`
	Transform  string     `json:"transform"`
	Evidence   []SampleEv `json:"evidence"`
	// AmbiguousBoundaries is the number of boundary samples whose ratio was
	// not pinned to a single value.
	AmbiguousBoundaries int `json:"ambiguousBoundaries"`
}

// BandStatus is the colour-determination status of one band position.
type BandStatus string

const (
	// Determined means the band's colour is pinned by the evidence.
	Determined BandStatus = "determined"
	// Mixed means the band lies on a boundary whose ratio was not pinned, so
	// its local colour is a blend that the evidence does not resolve.
	Mixed BandStatus = "mixed"
	// Unobserved means no sample covers the band, so its colour is untested.
	Unobserved BandStatus = "unobserved"
)

// BandFinding records the status of one band position for one surviving run.
type BandFinding struct {
	LabelIndex int        `json:"labelIndex"`
	Transform  string     `json:"transform"`
	Band       int        `json:"band"`
	Status     BandStatus `json:"status"`
	Message    string     `json:"message"`
	// PossibleColours is filled for non-Determined statuses: the distinct
	// band colours still compatible at this position, sorted.
	PossibleColours []string `json:"possibleColours,omitempty"`
	Evidence        []int    `json:"evidence,omitempty"`
}

// Report is the synthesised output. Runs lists every (label, transform) pair
// that survives; Undetermined lists every band position that the evidence does
// not pin down.
type Report struct {
	Runs         []Run         `json:"runs"`
	Undetermined []BandFinding `json:"undetermined"`
}

// ViableLabels returns the distinct label indices that survive, in order.
func (r *Report) ViableLabels() []int {
	seen := map[int]bool{}
	var out []int
	for _, run := range r.Runs {
		if !seen[run.LabelIndex] {
			seen[run.LabelIndex] = true
			out = append(out, run.LabelIndex)
		}
	}
	return out
}

// ErrEmptyInput is returned when the candidate set has no labels.
var ErrEmptyInput = errors.New("labelcheck: candidates must contain at least one label")

// Solve checks every transform against every calibration swatch, then traces
// every viable label through the samples. Output order is deterministic.
func Solve(p *Problem) (*Report, error) {
	if err := p.Validate(); err != nil {
		return nil, err
	}

	okT, err := viableTransforms(p)
	if err != nil {
		return nil, err
	}

	rep := &Report{Runs: []Run{}, Undetermined: []BandFinding{}}
	for li := range p.Candidates.Labels {
		for _, ti := range okT {
			t := &p.Transforms[ti]
			ev, err := traceLabel(p, li, t)
			if err != nil {
				return nil, err
			}
			if ev == nil {
				continue
			}
			run := Run{
				LabelIndex: li,
				Label:      p.Candidates.Labels[li],
				Transform:  t.ID,
				Evidence:   ev,
			}
			for _, e := range ev {
				if e.Kind == Boundary && !e.Pinned {
					run.AmbiguousBoundaries++
				}
			}
			rep.Runs = append(rep.Runs, run)
			rep.Undetermined = append(rep.Undetermined, findingsFor(p, li, t, ev)...)
		}
	}

	sort.SliceStable(rep.Runs, func(i, j int) bool {
		if rep.Runs[i].LabelIndex != rep.Runs[j].LabelIndex {
			return rep.Runs[i].LabelIndex < rep.Runs[j].LabelIndex
		}
		return rep.Runs[i].Transform < rep.Runs[j].Transform
	})
	sort.SliceStable(rep.Undetermined, func(i, j int) bool {
		a, b := rep.Undetermined[i], rep.Undetermined[j]
		if a.LabelIndex != b.LabelIndex {
			return a.LabelIndex < b.LabelIndex
		}
		if a.Band != b.Band {
			return a.Band < b.Band
		}
		return a.Transform < b.Transform
	})
	return rep, nil
}

// viableTransforms returns the transform indices, in input order, that explain
// every calibration swatch.
func viableTransforms(p *Problem) ([]int, error) {
	var out []int
	for i := range p.Transforms {
		t := &p.Transforms[i]
		ok := true
		for _, c := range p.Calibrations {
			if !mapsInto(t, c.Ref, c.Obs) {
				ok = false
				break
			}
		}
		if ok {
			out = append(out, i)
		}
	}
	return out, nil
}

// mapsInto reports whether the transform maps colour c into interval ch.
// Equality is allowed on both endpoints; a reversed interval never matches.
func mapsInto(t *Transform, c [NumAxes]float64, ch Channel) bool {
	pred := t.Apply(c)
	eps := t.epsilon()
	for a := 0; a < NumAxes; a++ {
		if ch.Low[a] > ch.High[a] {
			return false
		}
		if pred[a] < ch.Low[a]-eps || pred[a] > ch.High[a]+eps {
			return false
		}
	}
	return true
}

// Apply performs the fade mapping for a concrete colour.
func (t *Transform) Apply(c [NumAxes]float64) [NumAxes]float64 {
	var out [NumAxes]float64
	switch t.Kind {
	case KindMatrix:
		if t.Matrix == nil {
			return out
		}
		for r := 0; r < NumAxes; r++ {
			for k := 0; k < NumAxes; k++ {
				out[r] += t.Matrix[r][k] * c[k]
			}
		}
	case KindChannelScale:
		for a := 0; a < NumAxes; a++ {
			out[a] = t.Scaling[a]*c[a] + t.Offset[a]
		}
	}
	return out
}

// mixture computes r*in + (1-r)*out.
func mixture(in, out [NumAxes]float64, r float64) [NumAxes]float64 {
	var c [NumAxes]float64
	for a := 0; a < NumAxes; a++ {
		c[a] = r*in[a] + (1-r)*out[a]
	}
	return c
}

// colourOf resolves band b of label li through the candidate colour table.
func colourOf(p *Problem, li, b int) ([NumAxes]float64, error) {
	bands := p.Candidates.Labels[li].Bands
	if b < 0 || b >= len(bands) {
		return [NumAxes]float64{}, fmt.Errorf("label %d has no band %d", li, b)
	}
	name := bands[b]
	v, ok := p.Candidates.Colours[name]
	if !ok {
		return [NumAxes]float64{}, fmt.Errorf("label %d band %d references unknown colour %q", li, b, name)
	}
	return v, nil
}

// traceLabel explains every sample for label li under transform t. It returns
// nil evidence when the label does not survive.
func traceLabel(p *Problem, li int, t *Transform) ([]SampleEv, error) {
	lab := p.Candidates.Labels[li]
	n := len(lab.Bands)

	// Forward-only head: ordinals must be non-decreasing in scan order.
	for i := 1; i < len(p.Samples); i++ {
		if p.Samples[i].Ord < p.Samples[i-1].Ord {
			return nil, fmt.Errorf("samples are not in forward order at index %d", i)
		}
	}

	ev := make([]SampleEv, 0, len(p.Samples))
	for si, s := range p.Samples {
		ch := *s.Channel
		base := SampleEv{
			Index: si,
			ID:    s.ID,
			Kind:  s.Kind,
			Ord:   s.Ord,
			Channel: [NumAxes][2]float64{
				{ch.Low[0], ch.High[0]},
				{ch.Low[1], ch.High[1]},
				{ch.Low[2], ch.High[2]},
			},
		}
		switch s.Kind {
		case Inside:
			if s.Ord >= n {
				// The scan reaches a band this shorter candidate does not
				// have, so this label cannot explain the scan.
				return nil, nil
			}
			c, err := colourOf(p, li, s.Ord)
			if err != nil {
				return nil, err
			}
			if !mapsInto(t, c, ch) {
				return nil, nil
			}
			base.Colours = []string{lab.Bands[s.Ord]}
			base.MixRatio = 0
			base.Pinned = true
			base.Predicted = t.Apply(c)
			ev = append(ev, base)
		case Boundary:
			if s.Ord >= n-1 {
				// No pair of adjacent bands at this position for this
				// candidate, so the scan cannot be explained by it.
				return nil, nil
			}
			if s.Spec == nil {
				return nil, fmt.Errorf("boundary sample %d has no ratio spec", si)
			}
			c1, err := colourOf(p, li, s.Ord)
			if err != nil {
				return nil, err
			}
			c2, err := colourOf(p, li, s.Ord+1)
			if err != nil {
				return nil, err
			}
			ratios, err := s.Spec.Resolve()
			if err != nil {
				return nil, fmt.Errorf("sample %d: %w", si, err)
			}
			var okRatios []float64
			for _, r := range ratios {
				if mapsInto(t, mixture(c1, c2, r), ch) {
					okRatios = append(okRatios, r)
				}
			}
			if len(okRatios) == 0 {
				return nil, nil
			}
			base.Colours = []string{lab.Bands[s.Ord], lab.Bands[s.Ord+1]}
			base.MixRatios = okRatios
			base.MixRatio = okRatios[0]
			base.Pinned = len(okRatios) == 1
			base.Predicted = t.Apply(mixture(c1, c2, okRatios[0]))
			ev = append(ev, base)
		default:
			return nil, fmt.Errorf("sample %d has unknown kind %q", si, s.Kind)
		}
	}
	return ev, nil
}

// findingsFor derives which band positions of a surviving run the evidence
// cannot pin down.
//
// A band is "determined" when an interior sample covers it, or when the only
// thing touching it is a boundary whose ratio was pinned to a single value.
// It is "mixed" when its local colour depends on a boundary ratio that the
// finite ratio set and the measured interval leave unresolved. It is
// "unobserved" when no sample covers it at all.
func findingsFor(p *Problem, li int, t *Transform, ev []SampleEv) []BandFinding {
	lab := p.Candidates.Labels[li]
	n := len(lab.Bands)

	type acc struct {
		touched  bool
		interior bool // an interior sample covers this band
		mixedBy  map[int]bool
		colours  map[string]bool
	}
	bands := make([]acc, n)
	for b := range bands {
		bands[b].mixedBy = map[int]bool{}
		bands[b].colours = map[string]bool{}
	}
	for _, e := range ev {
		switch e.Kind {
		case Inside:
			bands[e.Ord].touched = true
			bands[e.Ord].interior = true
			bands[e.Ord].colours[lab.Bands[e.Ord]] = true
		case Boundary:
			b0, b1 := e.Ord, e.Ord+1
			bands[b0].touched, bands[b1].touched = true, true
			if !e.Pinned {
				// The mix ratio is ambiguous, so the local colour on both
				// sides of the border is a blend the evidence does not pin.
				for _, b := range []int{b0, b1} {
					bands[b].mixedBy[e.Index] = true
					bands[b].colours[lab.Bands[b0]] = true
					bands[b].colours[lab.Bands[b1]] = true
				}
			}
		}
	}

	var out []BandFinding
	for b := 0; b < n; b++ {
		a := bands[b]
		switch {
		case !a.touched:
			out = append(out, BandFinding{
				LabelIndex: li,
				Transform:  t.ID,
				Band:       b,
				Status:     Unobserved,
				Message:    "no sample covers this band",
			})
		case len(a.mixedBy) > 0 && !a.interior:
			idx := make([]int, 0, len(a.mixedBy))
			for i := range a.mixedBy {
				idx = append(idx, i)
			}
			sort.Ints(idx)
			out = append(out, BandFinding{
				LabelIndex:      li,
				Transform:       t.ID,
				Band:            b,
				Status:          Mixed,
				Message:         "boundary ratio not pinned; local colour is a blend",
				PossibleColours: sortedKeys(a.colours),
				Evidence:        idx,
			})
		}
	}
	return out
}

func sortedKeys(m map[string]bool) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

// Validate checks every problem invariant without solving it. It rejects
// unknown kinds, reversed or negative intervals, unknown colours, malformed
// transforms, and non-forward sample order.
func (p *Problem) Validate() error {
	if p == nil {
		return fmt.Errorf("labelcheck: nil problem")
	}
	if p.Candidates == nil {
		return fmt.Errorf("labelcheck: nil candidate sequence")
	}
	if len(p.Candidates.Labels) == 0 {
		return ErrEmptyInput
	}
	if len(p.Transforms) == 0 {
		return fmt.Errorf("labelcheck: no candidate transforms")
	}
	for i := range p.Candidates.Labels {
		lab := &p.Candidates.Labels[i]
		if len(lab.Bands) == 0 {
			return fmt.Errorf("label %d has no bands", i)
		}
		for b, name := range lab.Bands {
			if _, ok := p.Candidates.Colours[name]; !ok {
				return fmt.Errorf("label %d band %d references unknown colour %q", i, b, name)
			}
		}
	}
	for i := range p.Transforms {
		t := &p.Transforms[i]
		if t.ID == "" {
			return fmt.Errorf("transform %d has empty id", i)
		}
		switch t.Kind {
		case KindMatrix:
			if t.Matrix == nil {
				return fmt.Errorf("transform %q: matrix kind missing matrix", t.ID)
			}
		case KindChannelScale:
		default:
			return fmt.Errorf("transform %q: unknown kind %q", t.ID, t.Kind)
		}
	}
	for _, c := range p.Calibrations {
		if err := checkChannel(c.Obs); err != nil {
			return fmt.Errorf("calibration %q: %w", c.ID, err)
		}
	}
	for i, s := range p.Samples {
		if s.Kind != Inside && s.Kind != Boundary {
			return fmt.Errorf("sample %d has unknown kind %q", i, s.Kind)
		}
		if s.Channel == nil {
			return fmt.Errorf("sample %d has no channel", i)
		}
		if err := checkChannel(*s.Channel); err != nil {
			return fmt.Errorf("sample %d: %w", i, err)
		}
		if s.Kind == Inside && s.Ord < 0 {
			return fmt.Errorf("sample %d has negative ordinal", i)
		}
		if s.Kind == Boundary {
			if s.Ord < 0 {
				return fmt.Errorf("sample %d has negative ordinal", i)
			}
			if s.Spec == nil {
				return fmt.Errorf("sample %d is a boundary sample without a ratio spec", i)
			}
			if _, err := s.Spec.Resolve(); err != nil {
				return fmt.Errorf("sample %d: %w", i, err)
			}
		}
	}
	for i := 1; i < len(p.Samples); i++ {
		if p.Samples[i].Ord < p.Samples[i-1].Ord {
			return fmt.Errorf("samples are not in forward order at index %d", i)
		}
	}
	return nil
}

func checkChannel(ch Channel) error {
	for a := 0; a < NumAxes; a++ {
		if ch.Low[a] > ch.High[a] {
			return fmt.Errorf("axis %d has reversed interval", a)
		}
		if ch.Low[a] < 0 {
			return fmt.Errorf("axis %d has a negative low bound", a)
		}
	}
	return nil
}

// ProblemFromJSON decodes a problem description, rejecting unknown fields.
func ProblemFromJSON(data []byte) (*Problem, error) {
	var p Problem
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&p); err != nil {
		return nil, err
	}
	return &p, nil
}

// String renders a stable human-readable summary of the report.
func (r *Report) String() string {
	var b strings.Builder
	viable := r.ViableLabels()
	fmt.Fprintf(&b, "viable labels: %v\n", viable)
	for _, run := range r.Runs {
		fmt.Fprintf(&b, "label %d [%s] transform %s\n", run.LabelIndex, strings.Join(run.Label.Bands, ","), run.Transform)
		for _, e := range run.Evidence {
			fmt.Fprintf(&b, "  %-8s ord=%d %v r=%g pinned=%v\n", e.Kind, e.Ord, e.Colours, e.MixRatio, e.Pinned)
		}
	}
	if len(r.Undetermined) > 0 {
		fmt.Fprintf(&b, "undetermined bands:\n")
		for _, f := range r.Undetermined {
			fmt.Fprintf(&b, "  label %d transform %s band %d: %s %v\n", f.LabelIndex, f.Transform, f.Band, f.Status, f.PossibleColours)
		}
	}
	return b.String()
}
