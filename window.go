package windowintegral

import (
	"fmt"
	"math/big"
)

// Operator is a composable window operator: it evaluates one Window over a
// Curve and returns the full Result (area, coverage, missing time and exact
// rational average).
type Operator func(c *Curve, w Window) Result

// Integrate is the standard Operator implemented by Curve.Window.
func Integrate(c *Curve, w Window) Result { return c.Window(w) }

// MapWindows applies op to every window and returns results in order.
func MapWindows(c *Curve, windows []Window, op Operator) []Result {
	out := make([]Result, len(windows))
	for i, w := range windows {
		out[i] = op(c, w)
	}
	return out
}

// Tumbling partitions [start, end) into consecutive half-open windows of at
// most size length. The final window is shortened to end when the range is
// not an exact multiple. A non-positive size or empty range yields nil.
func Tumbling(start, end, size int64) []Window {
	if size <= 0 || end <= start {
		return nil
	}
	var out []Window
	for t := start; t < end; t += size {
		e := t + size
		if e > end || e < t { // e < t guards integer overflow
			e = end
		}
		out = append(out, Window{Start: t, End: e})
		if e == end {
			break
		}
	}
	return out
}

// Sliding returns fixed-size half-open windows [t, t+size) stepping by step
// while the whole window fits inside [start, end].
func Sliding(start, end, size, step int64) []Window {
	if size <= 0 || step <= 0 || end <= start || start+size > end {
		return nil
	}
	var out []Window
	for t := start; t+size <= end; t += step {
		if t < start { // overflow guard
			break
		}
		out = append(out, Window{Start: t, End: t + size})
	}
	return out
}

// Window integrates the curve over the half-open window w.
//
// Each adjacent sample pair defines one linear segment. A segment is clipped
// to the window by interval intersection; this also handles a window lying
// completely between two samples where neither endpoint sample belongs to
// the window (the line is evaluated at the two window edges). Explicit gaps
// are removed from the integrated pieces and accumulated as MissingTime.
// Boundary timestamps are single canonical points, so a join between two
// shards never contributes an extra segment.
func (c *Curve) Window(w Window) Result {
	r := Result{Window: w, Area: new(big.Rat)}
	if c == nil || w.End <= w.Start {
		return r
	}

	// Missing duration: union of explicit gaps intersecting the window.
	for _, g := range c.gaps {
		lo := maxInt64(g.Start, w.Start)
		hi := minInt64(g.End, w.End)
		if lo < hi {
			r.MissingTime += hi - lo
			r.GapHits++
		}
	}

	// Defined linear segments between adjacent canonical samples.
	for i := 0; i+1 < len(c.samples); i++ {
		a := c.samples[i]
		b := c.samples[i+1]
		t0, t1 := a.Time, b.Time
		if t1 <= t0 {
			continue
		}
		L := maxInt64(t0, w.Start)
		R := minInt64(t1, w.End)
		if L >= R {
			continue // no positive-length intersection (endpoints measure zero)
		}
		r.Segments++

		for _, piece := range subtractGaps(L, R, c.gaps) {
			x, y := piece[0], piece[1]
			if x >= y {
				continue
			}
			r.Area.Add(r.Area, segmentArea(t0, a.Value, b.Value, t1, x, y))
			r.CoveredTime += y - x
		}
	}

	if r.CoveredTime > 0 {
		r.Average = new(big.Rat).Quo(r.Area, big.NewRat(r.CoveredTime, 1))
	}
	r.UncoveredTime = w.Length() - r.CoveredTime - r.MissingTime
	if r.UncoveredTime < 0 {
		// Defensive: gap carving and segment clipping are disjoint by
		// construction, so this cannot happen with canonical gaps.
		r.UncoveredTime = 0
	}
	return r
}

// subtractGaps returns the sub-intervals of [L,R) not covered by any
// canonical (already merged, sorted) gap.
func subtractGaps(L, R int64, gaps []Gap) [][2]int64 {
	var pieces [][2]int64
	cur := L
	for _, g := range gaps {
		gs := maxInt64(g.Start, L)
		ge := minInt64(g.End, R)
		if gs >= ge {
			continue
		}
		if gs > cur {
			pieces = append(pieces, [2]int64{cur, minInt64(gs, R)})
		}
		if ge > cur {
			cur = ge
		}
	}
	if cur < R {
		pieces = append(pieces, [2]int64{cur, R})
	}
	return pieces
}

// segmentArea integrates the linear function through (t0,v0)-(t1,v1) over
// [x,y] (a sub-interval of [t0,t1]) exactly.
func segmentArea(t0 int64, v0, v1 *big.Rat, t1, x, y int64) *big.Rat {
	fx := LinearValue(t0, v0, t1, v1, x)
	fy := LinearValue(t0, v0, t1, v1, y)
	height := big.NewRat(y-x, 1)
	trapezoid := new(big.Rat).Mul(new(big.Rat).Add(fx, fy), big.NewRat(1, 2))
	return new(big.Rat).Mul(trapezoid, height)
}

// Aggregate sums window results into one Summary.
func Aggregate(results []Result) Summary {
	s := Summary{WindowCount: len(results), Area: new(big.Rat)}
	for _, r := range results {
		s.Area.Add(s.Area, ratOrZero(r.Area))
		s.CoveredTime += r.CoveredTime
		s.MissingTime += r.MissingTime
		s.UncoveredTime += r.UncoveredTime
	}
	if s.CoveredTime > 0 {
		s.Average = new(big.Rat).Quo(s.Area, big.NewRat(s.CoveredTime, 1))
	}
	return s
}

// Equal reports whether two results are exactly equal, including rational
// values and nil averages.
func (r Result) Equal(o Result) bool {
	if r.Window != o.Window ||
		r.CoveredTime != o.CoveredTime ||
		r.MissingTime != o.MissingTime ||
		r.UncoveredTime != o.UncoveredTime ||
		r.Segments != o.Segments ||
		r.GapHits != o.GapHits {
		return false
	}
	return ratEqual(r.Area, o.Area) && ratEqual(r.Average, o.Average)
}

func ratEqual(a, b *big.Rat) bool {
	if a == nil || b == nil {
		return a == b
	}
	return a.Cmp(b) == 0
}

// AreaString returns the exact area as a rational string (e.g. "275/3").
func (r Result) AreaString() string { return ratOrZero(r.Area).RatString() }

// AverageString returns the exact average as a rational string, or "-" when
// there is no covered time.
func (r Result) AverageString() string {
	if r.Average == nil {
		return "-"
	}
	return r.Average.RatString()
}

// String renders a compact human-readable result.
func (r Result) String() string {
	return fmt.Sprintf("Window[%d,%d): area=%s covered=%d missing=%d uncovered=%d avg=%s segments=%d",
		r.Window.Start, r.Window.End, r.AreaString(), r.CoveredTime,
		r.MissingTime, r.UncoveredTime, r.AverageString(), r.Segments)
}

// String renders a compact human-readable summary.
func (s Summary) String() string {
	avg := "-"
	if s.Average != nil {
		avg = s.Average.RatString()
	}
	return fmt.Sprintf("Summary(windows=%d area=%s covered=%d missing=%d uncovered=%d avg=%s)",
		s.WindowCount, ratOrZero(s.Area).RatString(), s.CoveredTime,
		s.MissingTime, s.UncoveredTime, avg)
}
