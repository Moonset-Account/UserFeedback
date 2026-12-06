// Package adpcmseam implements forensic seam-feasibility analysis for two
// segments of adaptive differential code (IMA/DVI ADPCM style).
//
// The coding rule used by the shipped default matches the case description:
// for every code, the integer sample is first updated from the *current* step
// index and saturated, after which the step index is updated through a table
// and truncated (clamped) to its legal range. The canonical IMA/DVI tables are
// provided as the default Rule; the table fields are exported so that a
// case-specific rule supplied with the evidence can be substituted.
//
// The package is intentionally standard-library only and works fully offline.
package adpcmseam

import "fmt"

// Canonical IMA/DVI ADPCM limits.
const (
	// DefaultSampleMin is the lower saturation bound of the 16-bit predictor.
	DefaultSampleMin int32 = -32768
	// DefaultSampleMax is the upper saturation bound of the 16-bit predictor.
	DefaultSampleMax int32 = 32767
	// DefaultIndexMin is the lower step-index bound (table row 0).
	DefaultIndexMin = 0
	// DefaultIndexMax is the upper step-index bound (table row 88).
	DefaultIndexMax = 88
	// CodeCount is the number of 4-bit codes (nibbles).
	CodeCount = 16
)

// imaStepTable is the canonical 89-entry IMA ADPCM step-size table, indexed
// by the truncated step index 0..88.
var imaStepTable = []int32{
	7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
	19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
	50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
	130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
	337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
	876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
	2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
	5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
	15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
}

// imaIndexDelta is the canonical 16-entry step-index update table. Each code
// adds its entry to the current index; the result is then truncated to
// [IndexMin, IndexMax].
var imaIndexDelta = []int{
	-1, -1, -1, -1, 2, 4, 6, 8,
	-1, -1, -1, -1, 2, 4, 6, 8,
}

// Rule describes one adaptive differential coding rule.
//
// The sample reconstruction is the canonical 4-bit IMA/DVI formula driven by
// StepTable; IndexDelta is the per-code index update table consumed in phase
// two. All arithmetic is performed in int64 before saturation so that no
// intermediate overflow is possible.
type Rule struct {
	// SampleMin/SampleMax are the inclusive integer saturation bounds.
	SampleMin int32
	SampleMax int32
	// IndexMin/IndexMax are the inclusive truncated step-index bounds.
	IndexMin int
	IndexMax int
	// StepTable has exactly IndexMax-IndexMin+1 positive entries.
	StepTable []int32
	// IndexDelta has exactly CodeCount entries, one per code.
	IndexDelta []int
}

// DefaultRule returns a fresh copy of the canonical IMA/DVI rule. The returned
// slices are owned by the caller and may be edited without affecting other
// calls.
func DefaultRule() *Rule {
	return &Rule{
		SampleMin:  DefaultSampleMin,
		SampleMax:  DefaultSampleMax,
		IndexMin:   DefaultIndexMin,
		IndexMax:   DefaultIndexMax,
		StepTable:  append([]int32(nil), imaStepTable...),
		IndexDelta: append([]int(nil), imaIndexDelta...),
	}
}

// validate checks that the rule tables are self-consistent.
func (r *Rule) validate() error {
	if r == nil {
		return fmt.Errorf("adpcmseam: nil rule")
	}
	if r.SampleMin > r.SampleMax {
		return fmt.Errorf("adpcmseam: sample bounds inverted: min=%d max=%d", r.SampleMin, r.SampleMax)
	}
	if r.IndexMin > r.IndexMax {
		return fmt.Errorf("adpcmseam: index bounds inverted: min=%d max=%d", r.IndexMin, r.IndexMax)
	}
	wantSteps := r.IndexMax - r.IndexMin + 1
	if len(r.StepTable) != wantSteps {
		return fmt.Errorf("adpcmseam: StepTable length %d does not match index span %d", len(r.StepTable), wantSteps)
	}
	for i, step := range r.StepTable {
		if step <= 0 {
			return fmt.Errorf("adpcmseam: StepTable[%d]=%d must be positive", i, step)
		}
	}
	if len(r.IndexDelta) != CodeCount {
		return fmt.Errorf("adpcmseam: IndexDelta length %d must be %d (one entry per 4-bit code)", len(r.IndexDelta), CodeCount)
	}
	return nil
}

// ValidCode reports whether code indexes an entry of the index table.
func (r *Rule) ValidCode(code int) bool {
	return code >= 0 && code < len(r.IndexDelta)
}

func clampInt64(v, lo, hi int64) int32 {
	if v < lo {
		return int32(lo)
	}
	if v > hi {
		return int32(hi)
	}
	return int32(v)
}

func clampInt(v, lo, hi int) int {
	if v < lo {
		return lo
	}
	if v > hi {
		return hi
	}
	return v
}

// StepAt returns the step-table entry for index, truncating index into the
// legal range first.
func (r *Rule) StepAt(index int) int32 {
	i := clampInt(index, r.IndexMin, r.IndexMax) - r.IndexMin
	return r.StepTable[i]
}

// Offset computes the signed additive sample change produced by code when the
// current step index is index. It implements the canonical IMA/DVI nibble
// reconstruction:
//
//	mag = step>>3
//	    + (code&0x4 ? step      : 0)
//	    + (code&0x2 ? step>>1   : 0)
//	    + (code&0x1 ? step>>2   : 0)
//	offset = code&0x8 ? -mag : mag
func (r *Rule) Offset(code, index int) int64 {
	step := int64(r.StepAt(index))
	mag := step >> 3
	if code&0x4 != 0 {
		mag += step
	}
	if code&0x2 != 0 {
		mag += step >> 1
	}
	if code&0x1 != 0 {
		mag += step >> 2
	}
	if code&0x8 != 0 {
		return -mag
	}
	return mag
}

// ApplySample is phase one of the mandated rule: update the integer sample
// using the CURRENT step index and saturate the result.
func (r *Rule) ApplySample(sample int32, index, code int) int32 {
	return clampInt64(int64(sample)+r.Offset(code, index), int64(r.SampleMin), int64(r.SampleMax))
}

// ApplyIndex is phase two: update the step index through IndexDelta and
// truncate (clamp) it to [IndexMin, IndexMax].
func (r *Rule) ApplyIndex(index, code int) int {
	return clampInt(index+r.IndexDelta[code], r.IndexMin, r.IndexMax)
}

// Apply decodes one code in the required order (sample/saturate first, index
// table update/truncate second).
func (r *Rule) Apply(state State, code int) State {
	return State{
		Sample: r.ApplySample(state.Sample, state.Index, code),
		Index:  r.ApplyIndex(state.Index, code),
	}
}
