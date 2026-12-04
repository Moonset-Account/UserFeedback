package windowintegral

import (
	"math/big"
	"testing"
)

func rampCurve() *Curve {
	return NewCurve([]Sample{
		sample(0, "0", 1),
		sample(10, "10", 1),
	}, nil)
}

func TestLinearRampFullWindow(t *testing.T) {
	c := rampCurve()
	r := c.Window(Window{Start: 0, End: 10})
	assertRat(t, r.Area, "50", "area")
	assertInt(t, r.CoveredTime, 10, "covered")
	assertInt(t, r.MissingTime, 0, "missing")
	assertInt(t, r.UncoveredTime, 0, "uncovered")
	assertRat(t, r.Average, "5", "average")
	assertInt(t, int64(r.Segments), 1, "segments")
}

func TestWindowFullyBetweenTwoSamplesUsesInterpolation(t *testing.T) {
	c := rampCurve()

	// Neither sample at 0 nor at 10 lies inside [4,6); the window still cuts
	// the only segment and must be integrated by interpolation.
	r := c.Window(Window{Start: 4, End: 6})
	assertRat(t, r.Area, "10", "area [4,6]") // integral of t from 4 to 6 = 10
	assertInt(t, r.CoveredTime, 2, "covered [4,6]")
	assertRat(t, r.Average, "5", "average [4,6]")

	// A unit window gives a fractional exact area 7/2.
	r2 := c.Window(Window{Start: 3, End: 4})
	assertRat(t, r2.Area, "7/2", "area [3,4]")
	assertInt(t, r2.CoveredTime, 1, "covered [3,4]")
	assertRat(t, r2.Average, "7/2", "average [3,4]")
}

func TestRationalEndpointValuesStayExact(t *testing.T) {
	c := NewCurve([]Sample{
		sample(0, "1/3", 1),
		sample(10, "2/3", 1),
	}, nil)

	r := c.Window(Window{Start: 0, End: 10})
	assertRat(t, r.Area, "5", "full area") // (1/3+2/3)/2*10
	assertRat(t, r.Average, "1/2", "full average")

	// Interior window with both edge values rational; exact throughout.
	r2 := c.Window(Window{Start: 2, End: 8})
	assertRat(t, r2.Area, "3", "interior area")
	assertInt(t, r2.CoveredTime, 6, "interior covered")
	assertRat(t, r2.Average, "1/2", "interior average")

	// Odd length and fractional slope: area must be an exact fraction.
	// f(t) = (10+t)/30; integral 1..4 = [t/3 + t^2/60]_1^4 = 8/5 - 7/20 = 5/4.
	r3 := c.Window(Window{Start: 1, End: 4})
	assertRat(t, r3.Area, "5/4", "odd window area")
	assertRat(t, r3.Average, "5/12", "odd window average")
}

func TestHalfOpenBoundaryWindows(t *testing.T) {
	c := NewCurve([]Sample{
		sample(0, "0", 1),
		sample(10, "10", 1),
		sample(20, "20", 1),
	}, nil)

	// Window ending exactly at a sample: the boundary point anchors the
	// segment but no extra length is counted beyond it.
	left := c.Window(Window{Start: 0, End: 10})
	assertRat(t, left.Area, "50", "left boundary window area")
	assertInt(t, left.CoveredTime, 10, "left boundary covered")

	// Window starting exactly at the same timestamp.
	right := c.Window(Window{Start: 10, End: 20})
	assertRat(t, right.Area, "150", "right boundary window area")
	assertInt(t, right.CoveredTime, 10, "right boundary covered")

	// The two adjacent half-open windows partition [0,20) with no overlap.
	full := c.Window(Window{Start: 0, End: 20})
	assertRat(t, full.Area, "200", "full area")
	partitionSum := new(big.Rat).Add(left.Area, right.Area)
	if partitionSum.Cmp(full.Area) != 0 {
		t.Fatalf("boundary windows do not partition area: %s + %s != %s",
			left.AreaString(), right.AreaString(), full.AreaString())
	}

	// Empty / reversed window yields zero and nil average.
	empty := c.Window(Window{Start: 5, End: 5})
	assertRat(t, empty.Area, "0", "empty area")
	assertInt(t, empty.CoveredTime, 0, "empty covered")
	assertNilRat(t, empty.Average, "empty average")

	// Window with no segment intersection reports uncovered time.
	disjoint := c.Window(Window{Start: 30, End: 31})
	assertRat(t, disjoint.Area, "0", "disjoint area")
	assertInt(t, disjoint.CoveredTime, 0, "disjoint covered")
	assertInt(t, disjoint.UncoveredTime, 1, "disjoint uncovered")
	assertNilRat(t, disjoint.Average, "disjoint average")
}

func TestExplicitGapCarvingAndMissingDuration(t *testing.T) {
	c := NewCurve([]Sample{
		sample(0, "0", 1),
		sample(10, "10", 1),
	}, []Gap{{Start: 3, End: 7}})

	full := c.Window(Window{Start: 0, End: 10})
	assertRat(t, full.Area, "30", "gap full area") // 9/2 + 51/2
	assertInt(t, full.CoveredTime, 6, "gap full covered")
	assertInt(t, full.MissingTime, 4, "gap full missing")
	assertInt(t, full.UncoveredTime, 0, "gap full uncovered")
	assertRat(t, full.Average, "5", "gap full average")
	assertInt(t, int64(full.GapHits), 1, "gap hits")

	cross := c.Window(Window{Start: 2, End: 8})
	assertRat(t, cross.Area, "10", "gap cross area") // 5/2 + 15/2
	assertInt(t, cross.CoveredTime, 2, "gap cross covered")
	assertInt(t, cross.MissingTime, 4, "gap cross missing")
	assertRat(t, cross.Average, "5", "gap cross average")

	inside := c.Window(Window{Start: 4, End: 5})
	assertRat(t, inside.Area, "0", "inside-gap area")
	assertInt(t, inside.CoveredTime, 0, "inside-gap covered")
	assertInt(t, inside.MissingTime, 1, "inside-gap missing")
	assertNilRat(t, inside.Average, "inside-gap average")

	before := c.Window(Window{Start: 0, End: 2})
	assertRat(t, before.Area, "2", "before-gap area")
	assertInt(t, before.CoveredTime, 2, "before-gap covered")
	assertInt(t, before.MissingTime, 0, "before-gap missing")
}

func TestOverlappingGapsAreUnioned(t *testing.T) {
	c := NewCurve([]Sample{
		sample(0, "0", 1),
		sample(10, "10", 1),
	}, []Gap{
		{Start: 1, End: 4},
		{Start: 3, End: 6}, // overlaps the first -> union [1,6)
	})
	gaps := c.Gaps()
	if len(gaps) != 1 || gaps[0] != (Gap{Start: 1, End: 6}) {
		t.Fatalf("gaps not unioned: %+v", gaps)
	}

	r := c.Window(Window{Start: 0, End: 10})
	assertInt(t, r.MissingTime, 5, "union gap missing")
	assertInt(t, r.CoveredTime, 5, "union gap covered")
	// area [0,1]: 1/2 ; area [6,10]: 32 ; total 65/2
	assertRat(t, r.Area, "65/2", "union gap area")
	assertRat(t, r.Average, "13/2", "union gap average")
}

func TestGapOutsideSampleRangeCountsMissing(t *testing.T) {
	c := NewCurve([]Sample{
		sample(0, "0", 1),
		sample(2, "2", 1),
	}, []Gap{{Start: 5, End: 9}})

	r := c.Window(Window{Start: 0, End: 10})
	assertRat(t, r.Area, "2", "out-of-range gap area")
	assertInt(t, r.CoveredTime, 2, "out-of-range gap covered")
	assertInt(t, r.MissingTime, 4, "out-of-range gap missing")
	assertInt(t, r.UncoveredTime, 4, "out-of-range gap uncovered")
}

func TestValueAtInterpolation(t *testing.T) {
	c := rampCurve()
	v, ok := c.ValueAt(5)
	if !ok {
		t.Fatal("ValueAt(5) not found")
	}
	assertRat(t, v, "5", "ValueAt(5)")

	v, ok = c.ValueAt(3)
	assertRat(t, v, "3", "ValueAt(3)")
	if _, ok := c.ValueAt(0); !ok {
		t.Fatal("ValueAt(0) should hit sample")
	}
	if _, ok := c.ValueAt(-1); ok {
		t.Fatal("ValueAt(-1) should be outside")
	}
	if _, ok := c.ValueAt(11); ok {
		t.Fatal("ValueAt(11) should be outside")
	}
}

func TestAggregateSumsAndRecomputesMean(t *testing.T) {
	c := rampCurve()
	rs := []Result{
		c.Window(Window{Start: 0, End: 5}),  // area 25/2, covered 5
		c.Window(Window{Start: 5, End: 10}), // area 75/2, covered 5
	}
	s := Aggregate(rs)
	if s.WindowCount != 2 {
		t.Fatalf("WindowCount = %d", s.WindowCount)
	}
	assertRat(t, s.Area, "50", "aggregate area")
	assertInt(t, s.CoveredTime, 10, "aggregate covered")
	assertRat(t, s.Average, "5", "aggregate average")
}
