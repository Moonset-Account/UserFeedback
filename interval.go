package shiftauth

import "time"

// Interval is a closed time interval [Start, End].
//
// Endpoints are included: a handover at Start or End is covered when every
// supporting record interval contains that endpoint.
type Interval struct {
	Start time.Time `json:"start"`
	End   time.Time `json:"end"`
}

// NewInterval creates a closed interval. It does not validate the ordering;
// Input.Validate and Analyze do.
func NewInterval(start, end time.Time) Interval {
	return Interval{Start: start, End: end}
}

// Valid reports whether both endpoints are set and Start <= End.
func (i Interval) Valid() bool {
	return !i.Start.IsZero() && !i.End.IsZero() && !i.End.Before(i.Start)
}

// Contains reports whether t belongs to the closed interval.
func (i Interval) Contains(t time.Time) bool {
	return !t.Before(i.Start) && !t.After(i.End)
}

// Intersect returns the closed intersection of i and other. The boolean is
// false when the intervals do not share even an endpoint.
func (i Interval) Intersect(other Interval) (Interval, bool) {
	return IntersectIntervals(i, other)
}

// Overlaps reports whether the two closed intervals share at least one time.
func (i Interval) Overlaps(other Interval) bool {
	_, ok := IntersectIntervals(i, other)
	return ok
}

// IntersectIntervals returns the closed intersection of a and b.
func IntersectIntervals(a, b Interval) (Interval, bool) {
	start := a.Start
	if b.Start.After(start) {
		start = b.Start
	}
	end := a.End
	if b.End.Before(end) {
		end = b.End
	}
	if end.Before(start) {
		return Interval{}, false
	}
	return Interval{Start: start, End: end}, true
}

// MergeIntervals merges overlapping or touching closed intervals and returns the
// result ordered by Start. Input intervals are not required to be sorted.
func MergeIntervals(intervals []Interval) []Interval {
	if len(intervals) == 0 {
		return nil
	}
	sorted := append([]Interval(nil), intervals...)
	sortIntervals(sorted)

	merged := make([]Interval, 0, len(sorted))
	current := sorted[0]
	for _, next := range sorted[1:] {
		if !next.Start.After(current.End) {
			if next.End.After(current.End) {
				current.End = next.End
			}
			continue
		}
		merged = append(merged, current)
		current = next
	}
	return append(merged, current)
}

func sortIntervals(intervals []Interval) {
	for i := 1; i < len(intervals); i++ {
		for j := i; j > 0 && intervals[j].Start.Before(intervals[j-1].Start); j-- {
			intervals[j], intervals[j-1] = intervals[j-1], intervals[j]
		}
	}
}
