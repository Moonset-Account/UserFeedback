package adpcmseam

import "fmt"

// State is a decoder state on the unified replay timeline.
//
// The timeline coordinate t is the number of codes already applied:
//   - t=0 is the initial state (the first segment's starting state);
//   - t=len(First.Codes) is the claimed seam state (end of segment one and
//     entry state of segment two);
//   - t=totalCodes is the state after the last code of segment two.
type State struct {
	Sample int32 `json:"sample"`
	Index  int   `json:"index"`
}

// Segment is one retained code segment. Codes are 4-bit values in [0,15] for
// the default rule.
type Segment struct {
	Name  string `json:"name,omitempty"`
	Codes []int  `json:"codes"`
}

// Witness is error-bearing sample corroboration at one timeline position.
//
// The decoded sample at Position At must satisfy
//
//	Value-Error <= sample <= Value+Error.
//
// At uses the unified timeline convention (see State): At=0 is the first
// segment's entry sample; At=len(First.Codes) is the seam sample; positions
// inside the second segment are computed with PositionAfterSecondCode.
//
// ID is a stable label used by exclusion explanations ("which new piece of
// evidence ruled out an originally feasible seam").
type Witness struct {
	ID    string `json:"id"`
	At    int    `json:"at"`
	Value int32  `json:"value"`
	Error int32  `json:"error"`
	Note  string `json:"note,omitempty"`
}

// Band returns the inclusive integer error band as int64 endpoints.
func (w Witness) Band() (lo, hi int64) {
	return int64(w.Value) - int64(w.Error), int64(w.Value) + int64(w.Error)
}

// PositionInitial is the timeline position of the first segment's entry state.
func PositionInitial() int { return 0 }

// PositionAfterFirstCode maps a 0-based code index inside segment one to the
// timeline position of the sample produced by that code.
func PositionAfterFirstCode(codeIndex int) int { return codeIndex + 1 }

// PositionAtSeam returns the seam timeline position given the first segment's
// code count.
func PositionAtSeam(firstCodeCount int) int { return firstCodeCount }

// PositionAfterSecondCode maps a 0-based code index inside segment two to the
// timeline position of the sample produced by that code.
func PositionAfterSecondCode(firstCodeCount, codeIndex int) int {
	return firstCodeCount + codeIndex + 1
}

// Replay decodes codes from start and returns the state path.
//
// path[t] is the state after applying t codes, so len(path)==len(codes)+1 and
// path[0]==start. The mandated update order is preserved inside Rule.Apply.
func Replay(r *Rule, codes []int, start State) ([]State, error) {
	if r == nil {
		r = DefaultRule()
	}
	if err := r.validate(); err != nil {
		return nil, err
	}
	for i, code := range codes {
		if !r.ValidCode(code) {
			return nil, fmt.Errorf("adpcmseam: code %d at code index %d is outside valid range [0,%d]",
				code, i, len(r.IndexDelta)-1)
		}
	}
	path := make([]State, len(codes)+1)
	path[0] = start
	for t, code := range codes {
		path[t+1] = r.Apply(path[t], code)
	}
	return path, nil
}

// VerifyWitnesses checks every witness against the replay path. path[t] must
// correspond to timeline position t (as returned by Replay). It returns the
// first violated witness, or nil when all corroboration holds.
func VerifyWitnesses(path []State, witnesses []Witness) error {
	for _, w := range witnesses {
		if w.At < 0 || w.At >= len(path) {
			return fmt.Errorf("adpcmseam: witness %q at position %d is outside path range [0,%d]",
				w.ID, w.At, len(path)-1)
		}
		lo, hi := w.Band()
		sample := int64(path[w.At].Sample)
		if sample < lo || sample > hi {
			return fmt.Errorf("adpcmseam: witness %q at position %d expects sample in [%d,%d] (value %d ± %d), replayed sample %d",
				w.ID, w.At, lo, hi, w.Value, w.Error, path[w.At].Sample)
		}
	}
	return nil
}

// NibblesFromBytes unpacks packed 4-bit ADPCM codes. When highNibbleFirst is
// true the high nibble of each byte is emitted first (the common WAV/IMA
// packing order); otherwise the low nibble is emitted first.
func NibblesFromBytes(data []byte, highNibbleFirst bool) []int {
	out := make([]int, 0, len(data)*2)
	for _, b := range data {
		hi := int(b >> 4)
		lo := int(b & 0x0F)
		if highNibbleFirst {
			out = append(out, hi, lo)
		} else {
			out = append(out, lo, hi)
		}
	}
	return out
}
