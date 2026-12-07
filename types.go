// Package disccompare compares two track-separated stereo reads of the same
// sealed audio disc.
//
// Coordinate convention:
//
//   - Sample positions and intervals are half-open: [Start, End).
//   - Each Track stores ordered stereo pairs. A pair is never split into two
//     independent channels during comparison.
//   - Tracks in a Reading are concatenated in supplied order to form the
//     reading's local sample timeline. Track-local intervals refer to the
//     samples of that track; Reading.Unreadable intervals refer to the
//     concatenated timeline.
//   - Reading.OffsetRange is the inclusive range of possible positions of
//     local sample zero on the common disc timeline.
//   - Delta is OffsetB - OffsetA. For Delta d, local sample i in A aligns
//     with local sample i-d in B.
//
// Only samples actually present in the supplied slices are compared. Missing
// samples are represented by unreadable intervals; absent trailing samples are
// never replaced with zero. A real (0, 0) stereo reading is an ordinary
// sample and participates in equality.
package disccompare

import (
	"errors"
	"sort"
)

// Sample is one integer stereo sample pair. Left and Right are kept paired.
type Sample struct {
	Left  int64
	Right int64
}

// Interval is a half-open sample interval [Start, End).
type Interval struct {
	Start int
	End   int
}

// Length returns the number of sample positions in the interval.
func (in Interval) Length() int { return in.End - in.Start }

// Valid reports whether the interval is non-empty and ordered.
func (in Interval) Valid() bool { return in.Start >= 0 && in.End > in.Start }

// Contains reports whether p is inside [Start, End).
func (in Interval) Contains(p int) bool { return in.Start <= p && p < in.End }

// Overlaps reports whether two half-open intervals share at least one point.
func (in Interval) Overlaps(other Interval) bool {
	return in.Start < other.End && other.Start < in.End
}

// Intersect returns the intersection and true when it is non-empty.
func (in Interval) Intersect(other Interval) (Interval, bool) {
	out := Interval{Start: maxInt(in.Start, other.Start), End: minInt(in.End, other.End)}
	return out, out.End > out.Start
}

// OffsetRange is an inclusive range of fixed device offsets.
type OffsetRange struct {
	Min int
	Max int
}

// Valid reports whether Min <= Max. Negative bounds are allowed because a
// drive's first returned sample may lie before the chosen disc origin.
func (r OffsetRange) Valid() bool { return r.Min <= r.Max }

// Track is one separately supplied track. Unreadable coordinates are local to
// Samples; they may overlap and need not be sorted.
type Track struct {
	ID         string
	Samples    []Sample
	Unreadable []Interval
}

// Reading is one drive's read of the disc. Tracks are ordered as they appear
// on the disc. Unreadable coordinates at this level use the concatenated
// track timeline.
type Reading struct {
	ID          string
	Tracks      []Track
	OffsetRange OffsetRange
	Unreadable  []Interval
}

// Options controls comparison output and conflict windows.
type Options struct {
	// ConflictContext is the number of aligned sample pairs shown on each
	// side of a located mismatch. A negative value is invalid. Zero means the
	// conflict window contains only the mismatching pair. The default used by
	// Compare is DefaultConflictContext.
	ConflictContext int

	// ConflictLimit is the maximum number of Conflict records retained for
	// each evaluated delta. Zero uses DefaultConflictLimit. Negative means
	// retain every conflict.
	ConflictLimit int
}

// DefaultConflictContext is the context used by Compare. CompareWithOptions
// treats a zero ConflictContext as a point-only conflict window.
const DefaultConflictContext = 4

// DefaultConflictLimit is used when Options.ConflictLimit is zero.
const DefaultConflictLimit = 1

// Status classifies one evaluated delta.
type Status string

const (
	// StatusCompatible has jointly readable evidence, at least one equal run,
	// and no mismatching pair.
	StatusCompatible Status = "compatible"

	// StatusContradiction has at least one jointly readable unequal pair.
	StatusContradiction Status = "contradiction"

	// StatusNoEvidence has no position where both readings are readable.
	StatusNoEvidence Status = "no_evidence"
)

// SampleRef identifies one sample in a source reading.
type SampleRef struct {
	ReadingID  string
	TrackIndex int
	TrackID    string
	FlatIndex  int
	LocalIndex int
}

// TrackSpan is the part of a ReadingSpan lying in one track.
type TrackSpan struct {
	TrackIndex int
	TrackID    string
	Local      Interval
}

// ReadingSpan is an interval in one reading's concatenated timeline, together
// with its track decomposition. For conflict windows Samples contains the
// copied stereo pairs in Flat order; match intervals do not copy samples.
type ReadingSpan struct {
	ReadingID string
	Flat      Interval
	Parts     []TrackSpan
	Samples   []Sample
}

// SharedInterval is one maximal run of exactly equal paired samples under a
// delta. Disc uses the deterministic representative placement
// OffsetA = minimum feasible A offset for the delta. The source spans give the
// same interval in each device's own coordinates.
type SharedInterval struct {
	Disc Interval
	A    ReadingSpan
	B    ReadingSpan
}

// DiscIntervalForOffsetA maps the A source span to disc coordinates using a
// caller-selected feasible OffsetA placement. SharedInterval.Disc uses the
// minimum feasible placement.
func (mi SharedInterval) DiscIntervalForOffsetA(offsetA int) Interval {
	return Interval{
		Start: offsetA + mi.A.Flat.Start,
		End:   offsetA + mi.A.Flat.End,
	}
}

// Conflict locates one unequal pair and the aligned read windows around it.
type Conflict struct {
	Delta         int
	AtA           int
	AtB           int
	A             SampleRef
	B             SampleRef
	AValue        Sample
	BValue        Sample
	WindowA       ReadingSpan
	WindowB       ReadingSpan
	WindowContext int
}

// Evaluation is the complete result for one candidate delta.
type Evaluation struct {
	Delta int

	// OffsetA/OffsetB is a deterministic feasible absolute placement. Only
	// Delta is identified by sample alignment; the common translation inside
	// the two allowed ranges is not evidence.
	OffsetA int
	OffsetB int

	// OffsetARange is the half-open range of all feasible OffsetA values for
	// Delta: [max(A.Min,B.Min-Delta), min(A.Max,B.Max-Delta)+1).
	OffsetARange Interval

	Status            Status
	ComparableSamples int
	MatchedSamples    int
	ConflictCount     int
	MatchIntervals    []SharedInterval
	Conflicts         []Conflict
}

// Report contains evaluations for every delta in the allowed difference range
// that has a non-empty sample overlap.
type Report struct {
	// FeasibleDeltaRange is the full integer range obtainable from the two
	// device offset ranges: [B.Min-A.Max, B.Max-A.Min].
	FeasibleDeltaRange Interval

	// Evaluations is sorted by Delta ascending.
	Evaluations []Evaluation

	// Compatible is the subset of Evaluations with StatusCompatible.
	Compatible []Evaluation

	// Contradictions contains the retained first conflict from every
	// contradictory evaluation, sorted by delta.
	Contradictions []Conflict
}

var (
	// ErrInvalidOffsetRange is returned when an offset range is inverted.
	ErrInvalidOffsetRange = errors.New("disccompare: offset range Min must be <= Max")

	// ErrInvalidOptions is returned for unsupported options.
	ErrInvalidOptions = errors.New("disccompare: invalid comparison options")
)

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func maxInt(a, b int) int {
	if a > b {
		return a
	}
	return b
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

// normalizeIntervals sorts, clamps to [0, length), and merges overlapping or
// adjacent intervals. Adjacent intervals are merged because an unreadable
// union has no gap between them.
func normalizeIntervals(in []Interval, length int) []Interval {
	if len(in) == 0 || length <= 0 {
		return nil
	}
	clipped := make([]Interval, 0, len(in))
	for _, in := range in {
		start := clampInt(in.Start, 0, length)
		end := clampInt(in.End, 0, length)
		if end <= start {
			continue
		}
		clipped = append(clipped, Interval{Start: start, End: end})
	}
	if len(clipped) == 0 {
		return nil
	}
	sort.Slice(clipped, func(i, j int) bool {
		if clipped[i].Start != clipped[j].Start {
			return clipped[i].Start < clipped[j].Start
		}
		return clipped[i].End < clipped[j].End
	})

	merged := clipped[:0]
	for _, iv := range clipped {
		if len(merged) == 0 || iv.Start > merged[len(merged)-1].End {
			merged = append(merged, iv)
			continue
		}
		if iv.End > merged[len(merged)-1].End {
			merged[len(merged)-1].End = iv.End
		}
	}
	return merged
}

// InterleavedToStereo converts interleaved integer channels such as
// [L0,R0,L1,R1] into paired samples. It returns an error for an odd-length
// slice because that would mean a channel was lost or mis-paired.
func InterleavedToStereo(data []int64) ([]Sample, error) {
	if len(data)%2 != 0 {
		return nil, errors.New("disccompare: interleaved channel data must have even length")
	}
	out := make([]Sample, len(data)/2)
	for i := range out {
		out[i] = Sample{Left: data[2*i], Right: data[2*i+1]}
	}
	return out, nil
}

// StereoToInterleaved flattens paired samples into [L0,R0,L1,R1].
func StereoToInterleaved(samples []Sample) []int64 {
	out := make([]int64, 0, 2*len(samples))
	for _, s := range samples {
		out = append(out, s.Left, s.Right)
	}
	return out
}
