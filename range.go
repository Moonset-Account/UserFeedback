package printercache

import (
	"errors"
	"sort"
)

// Range is a half-open byte interval [Lo, Hi) inside a raster page buffer.
// The print head reads a page as a set of strips; strips may be non-adjacent
// and a single consumption acknowledgement may cover several of them.
type Range struct {
	Lo int `json:"lo"`
	Hi int `json:"hi"`
}

// Valid reports whether r is a well-formed interval within a buffer of size n.
func (r Range) Valid(n int) bool {
	return r.Lo >= 0 && r.Hi > r.Lo && r.Hi <= n
}

// Contains reports whether the offset p lies inside the interval.
func (r Range) Contains(p int) bool { return r.Lo <= p && p < r.Hi }

// Empty reports whether the interval has no length.
func (r Range) Empty() bool { return r.Hi <= r.Lo }

// ErrInvalidRange is returned when a strip interval is malformed or outside
// the page buffer.
var ErrInvalidRange = errors.New("printercache: invalid strip range")

// normalizeRanges sorts intervals and merges overlapping or adjacent ones into
// a disjoint, ascending union. Input intervals are assumed individually valid.
func normalizeRanges(in []Range) []Range {
	if len(in) == 0 {
		return nil
	}
	rs := make([]Range, 0, len(in))
	for _, r := range in {
		if r.Empty() {
			continue
		}
		rs = append(rs, Range{Lo: r.Lo, Hi: r.Hi})
	}
	sort.Slice(rs, func(i, j int) bool {
		if rs[i].Lo != rs[j].Lo {
			return rs[i].Lo < rs[j].Lo
		}
		return rs[i].Hi < rs[j].Hi
	})
	out := make([]Range, 0, len(rs))
	for _, r := range rs {
		if len(out) == 0 || r.Lo > out[len(out)-1].Hi {
			out = append(out, r)
			continue
		}
		if r.Hi > out[len(out)-1].Hi {
			out[len(out)-1].Hi = r.Hi
		}
	}
	return out
}

// unionRanges returns the merged union of a and b.
func unionRanges(a, b []Range) []Range {
	return normalizeRanges(append(append([]Range{}, a...), b...))
}

// covers reports whether every byte of the dispatched union d is covered by the
// acknowledged union a. Integer byte intervals make exact coverage check
// straightforward and keep partial-strip acknowledgements observable.
func covers(d, a []Range) bool {
	d = normalizeRanges(d)
	a = normalizeRanges(a)
	if len(d) == 0 {
		return true
	}
	ai := 0
	for _, dr := range d {
		for ai < len(a) && a[ai].Hi <= dr.Lo {
			ai++
		}
		cursor := dr.Lo
		j := ai
		for j < len(a) && a[j].Lo <= cursor {
			if a[j].Hi > cursor {
				cursor = a[j].Hi
			}
			if cursor >= dr.Hi {
				break
			}
			j++
		}
		if cursor < dr.Hi {
			return false
		}
	}
	return true
}

// subtractRanges returns the parts of d not covered by a. The result is a
// disjoint ascending union of outstanding intervals.
func subtractRanges(d, a []Range) []Range {
	d = normalizeRanges(d)
	a = normalizeRanges(a)
	var out []Range
	for _, dr := range d {
		cursor := dr.Lo
		for _, ar := range a {
			if ar.Hi <= cursor {
				continue
			}
			if ar.Lo > dr.Hi {
				break
			}
			if ar.Lo > cursor {
				out = append(out, Range{Lo: cursor, Hi: minInt(ar.Lo, dr.Hi)})
			}
			if ar.Hi > cursor {
				cursor = ar.Hi
			}
			if cursor >= dr.Hi {
				break
			}
		}
		if cursor < dr.Hi {
			out = append(out, Range{Lo: cursor, Hi: dr.Hi})
		}
	}
	return normalizeRanges(out)
}

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}

// cloneRanges returns a defensive copy.
func cloneRanges(in []Range) []Range {
	if in == nil {
		return nil
	}
	out := make([]Range, len(in))
	copy(out, in)
	return out
}
