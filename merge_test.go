package windowintegral

import (
	"math/big"
	"math/rand"
	"testing"
)

// boundaryShards models two shards reporting the same timestamp t=10:
// the left shard ends at the left limit of t (t is its terminal anchor)
// and the right shard starts at the right limit of t (t is its initial
// anchor). Both carry the same boundary measurement value 10.
func boundaryShards() (Fragment, Fragment) {
	left := Fragment{
		ID: "shard-left",
		Samples: []Sample{
			sample(0, "0", 1),
			sample(10, "10", 1),
		},
	}
	right := Fragment{
		ID: "shard-right",
		Samples: []Sample{
			sample(10, "10", 1),
			sample(20, "20", 1),
		},
	}
	return left, right
}

func TestBoundaryJoinHasNoExtraSegment(t *testing.T) {
	left, right := boundaryShards()
	merged := MergeFragments(left, right)

	got := merged.Samples()
	if len(got) != 3 {
		t.Fatalf("merged samples = %d, want 3 (boundary point must collapse): %+v", len(got), got)
	}
	if got[1].Time != 10 || got[1].Value.Cmp(ratMust(t, "10")) != 0 {
		t.Fatalf("boundary sample wrong: %+v", got[1])
	}
	if count := countTime(merged.Samples(), 10); count != 1 {
		t.Fatalf("timestamp 10 appears %d times, want exactly 1", count)
	}

	windows := []Window{
		{Start: 0, End: 10},
		{Start: 10, End: 20},
		{Start: 5, End: 15},
		{Start: 9, End: 11},
		{Start: 0, End: 20},
		{Start: 2, End: 8},
		{Start: 12, End: 18},
	}
	lc := NewCurve(left.Samples, left.Gaps)
	rc := NewCurve(right.Samples, right.Gaps)
	for _, w := range windows {
		mr := merged.Window(w)

		// Summing the two independent shard evaluations must equal the
		// merged evaluation: at the join no segment may be counted twice
		// and no phantom join segment may appear.
		lr := lc.Window(w)
		rr := rc.Window(w)
		sumArea := new(big.Rat).Add(lr.Area, rr.Area)
		if sumArea.Cmp(mr.Area) != 0 {
			t.Fatalf("window %v: shard sum area %s != merged %s", w, sumArea.RatString(), mr.AreaString())
		}
		if lr.CoveredTime+rr.CoveredTime != mr.CoveredTime {
			t.Fatalf("window %v: covered sum %d != merged %d", w,
				lr.CoveredTime+rr.CoveredTime, mr.CoveredTime)
		}
		assertResultMatchesOracle(t, merged, append(append([]Sample{}, left.Samples...), right.Samples...), nil, w)
	}

	// Golden values for the crossing windows.
	assertRat(t, merged.Window(Window{Start: 5, End: 15}).Area, "100", "cross-boundary [5,15]")
	assertRat(t, merged.Window(Window{Start: 9, End: 11}).Area, "20", "cross-boundary [9,11]")
}

func TestBoundaryDuplicateResolvedByVersion(t *testing.T) {
	// Stale left-limit copy (version 1, value 10) vs corrected right-limit
	// copy (version 2, value 12) at the same timestamp.
	f := MergeFragments(
		Fragment{ID: "L", Samples: []Sample{sample(10, "10", 1)}},
		Fragment{ID: "R", Samples: []Sample{sample(10, "12", 2)}},
	)
	s := f.Samples()
	if len(s) != 1 {
		t.Fatalf("want single canonical point, got %d", len(s))
	}
	if s[0].Version != 2 || s[0].Value.Cmp(ratMust(t, "12")) != 0 {
		t.Fatalf("version resolution failed: %+v", s[0])
	}

	// Equal versions: higher exact Value wins the tie (order-independent).
	f2 := NewCurve([]Sample{
		Sample{Key: "zzz", Time: 1, Value: ratMust(t, "1"), Version: 1},
		Sample{Key: "aaa", Time: 1, Value: ratMust(t, "2"), Version: 1},
	}, nil)
	if got := f2.Samples()[0]; got.Key != "aaa" || got.Value.Cmp(ratMust(t, "2")) != 0 {
		t.Fatalf("value tie-break failed: %+v", got)
	}

	// Equal version and equal value: lexicographically smallest Key wins.
	f3 := NewCurve([]Sample{
		Sample{Key: "zzz", Time: 1, Value: ratMust(t, "5"), Version: 1},
		Sample{Key: "aaa", Time: 1, Value: ratMust(t, "5"), Version: 1},
	}, nil)
	if got := f3.Samples()[0]; got.Key != "aaa" || got.Value.Cmp(ratMust(t, "5")) != 0 {
		t.Fatalf("key tie-break failed: %+v", got)
	}
}

// threeShards returns three shards whose ranges touch at t=4 and t=8; each
// boundary timestamp is carried by both adjacent shards. The middle and last
// shards also contain explicit gaps.
func threeShards() (Fragment, Fragment, Fragment) {
	a := Fragment{ID: "A", Samples: []Sample{
		sample(0, "0", 1), sample(2, "2", 1), sample(4, "4", 1),
	}}
	b := Fragment{
		ID: "B",
		Samples: []Sample{
			sample(4, "4", 1), sample(6, "6", 1), sample(8, "8", 1),
		},
		Gaps: []Gap{{Start: 5, End: 6}},
	}
	c := Fragment{
		ID: "C",
		Samples: []Sample{
			sample(8, "8", 1), sample(10, "10", 1), sample(12, "12", 1),
		},
		Gaps: []Gap{{Start: 9, End: 10}},
	}
	return a, b, c
}

var groupingWindows = []Window{
	{Start: 0, End: 12},
	{Start: 0, End: 4},
	{Start: 4, End: 8},
	{Start: 8, End: 12},
	{Start: 1, End: 3},
	{Start: 5, End: 7},
	{Start: 9, End: 11},
	{Start: 3, End: 5},
	{Start: 7, End: 9},
	{Start: 4, End: 4},
	{Start: 0, End: 13},
	{Start: -1, End: 2},
}

func TestThreeShardsArbitraryGroupingIdentical(t *testing.T) {
	a, b, c := threeShards()
	allSamples := append(append([]Sample{}, a.Samples...), b.Samples...)
	allSamples = append(allSamples, c.Samples...)
	allGaps := append(append([]Gap{}, a.Gaps...), b.Gaps...)
	allGaps = append(allGaps, c.Gaps...)

	groupings := []*Curve{
		MergeFragments(a, b, c),
		MergeCurves(MergeFragments(a, b), MergeFragments(c)),
		MergeCurves(MergeFragments(a), MergeFragments(b, c)),
		MergeCurves(MergeFragments(a, c), MergeFragments(b)),
		MergeFragments(b, a, c),
		MergeFragments(c, b, a),
		MergeCurves(MergeCurves(NewCurve(a.Samples, a.Gaps), NewCurve(b.Samples, b.Gaps)), NewCurve(c.Samples, c.Gaps)),
	}

	reference := groupings[0]
	for gi, g := range groupings[1:] {
		if g.CanonicalString() != reference.CanonicalString() {
			t.Fatalf("grouping %d canonical timeline differs:\n ref: %s\n got: %s",
				gi+1, reference.CanonicalString(), g.CanonicalString())
		}
	}

	for wi, w := range groupingWindows {
		refRes := reference.Window(w)
		for gi, g := range groupings[1:] {
			got := g.Window(w)
			if !got.Equal(refRes) {
				t.Fatalf("window %d %v differs under grouping %d:\n ref: %s\n got: %s",
					wi, w, gi+1, refRes.String(), got.String())
			}
		}
		assertResultMatchesOracle(t, reference, allSamples, allGaps, w)
	}

	// Golden aggregate for the full range with both gaps carved.
	full := reference.Window(Window{Start: 0, End: 12})
	// Segments y=t: total integral 0..12 = 72. Gap [5,6) removes integral
	// t over [5,6] = 11/2; gap [9,10) removes 19/2. Area = 72 - 15 = 57.
	assertRat(t, full.Area, "57", "three-shard full area")
	assertInt(t, full.MissingTime, 2, "three-shard missing")
	assertInt(t, full.CoveredTime, 10, "three-shard covered")
	assertRat(t, full.Average, "57/10", "three-shard average")
}

func TestMergeDoesNotAliasCallerRats(t *testing.T) {
	s := sample(0, "1", 1)
	f := Fragment{ID: "x", Samples: []Sample{s}}
	c := MergeFragments(f)
	s.Value.SetString("999") // mutate the caller's rational
	got := c.Samples()[0]
	if got.Value.Cmp(ratMust(t, "1")) != 0 {
		t.Fatalf("curve aliases caller rat: got %s", got.Value.RatString())
	}
}

func TestMergeCurvesNilAndEmpty(t *testing.T) {
	if got := MergeCurves(nil, nil); got.Len() != 0 {
		t.Fatalf("MergeCurves(nil...) len = %d", got.Len())
	}
	c := MergeCurves(nil, NewCurve([]Sample{sample(1, "2", 1)}, nil), nil)
	if c.Len() != 1 {
		t.Fatalf("nil curves not ignored: len=%d", c.Len())
	}
}

// TestRandomizedGroupingAndOracle generates deterministic synthetic shards and
// checks every grouping converges to the same result and to the independent
// breakpoint oracle.
func TestRandomizedGroupingAndOracle(t *testing.T) {
	rng := rand.New(rand.NewSource(48074))
	for iter := 0; iter < 200; iter++ {
		frags := make([]Fragment, 3)
		var allSamples []Sample
		var allGaps []Gap
		for fi := range frags {
			f := Fragment{ID: "f" + string(rune('A'+fi))}
			n := 2 + rng.Intn(5)
			used := map[int64]bool{}
			for k := 0; k < n; k++ {
				tm := int64(rng.Intn(40))
				if used[tm] {
					continue
				}
				used[tm] = true
				val := int64(rng.Intn(21)) - 10
				s := Sample{
					Key:     "",
					Time:    tm,
					Value:   Rat(val, int64(1+rng.Intn(4))),
					Version: int64(rng.Intn(3)),
				}
				f.Samples = append(f.Samples, s)
				allSamples = append(allSamples, s)
			}
			ng := rng.Intn(3)
			for k := 0; k < ng; k++ {
				gs := int64(rng.Intn(38))
				g := Gap{Start: gs, End: gs + 1 + int64(rng.Intn(4))}
				f.Gaps = append(f.Gaps, g)
				allGaps = append(allGaps, g)
			}
			frags[fi] = f
		}

		w := Window{
			Start: int64(rng.Intn(12)),
			End:   12 + int64(rng.Intn(30)),
		}
		if w.End <= w.Start {
			w.End = w.Start + 1
		}

		canonical := MergeFragments(frags[0], frags[1], frags[2])
		other := MergeCurves(
			MergeFragments(frags[0], frags[2]),
			MergeFragments(frags[1]),
		)
		if canonical.CanonicalString() != other.CanonicalString() {
			t.Fatalf("iter %d: grouping canonical mismatch", iter)
		}
		assertResultMatchesOracle(t, canonical, allSamples, allGaps, w)
		got := canonical.Window(w)
		if !other.Window(w).Equal(got) {
			t.Fatalf("iter %d: grouping result mismatch for %v", iter, w)
		}
	}
}

func countTime(ss []Sample, t int64) int {
	n := 0
	for _, s := range ss {
		if s.Time == t {
			n++
		}
	}
	return n
}
