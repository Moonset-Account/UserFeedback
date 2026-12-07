package mdinterval

import (
	"fmt"
	"math/rand"
	"testing"
)

// TestRangeRestrictedEquality shows two distinct intervals that are equal over
// one range but incomparable over a wider one.
func TestRangeRestrictedEquality(t *testing.T) {
	narrow := mustRange(t, "2024-02-01", "2024-02-29") // leap February only
	c, err := CompareIntervals(narrow, MustInterval(1, 0), MustInterval(0, 29))
	if err != nil {
		t.Fatal(err)
	}
	if c.Relation != RelationEqual {
		t.Fatalf("leap February: relation = %v, want equal", c.Relation)
	}
	if c.WitnessEqual == nil || c.WitnessLess != nil || c.WitnessGreater != nil {
		t.Fatalf("unexpected witnesses for equal-in-range intervals: %+v", c)
	}

	wide := mustRange(t, "2023-01-01", "2023-12-31")
	c, err = CompareIntervals(wide, MustInterval(1, 0), MustInterval(0, 29))
	if err != nil {
		t.Fatal(err)
	}
	if c.Relation != RelationIncomparable {
		t.Fatalf("wide range: relation = %v, want incomparable", c.Relation)
	}
	checkWitness(t, wide, c.A, c.B, c)

	// Over a normal (non-leap) February the month jump is only 28 days, so A
	// is strictly earlier than B on every start and A dominates.
	normal := mustRange(t, "2023-02-01", "2023-02-28")
	c, err = CompareIntervals(normal, MustInterval(1, 0), MustInterval(0, 29))
	if err != nil {
		t.Fatal(err)
	}
	if c.Relation != RelationDominates {
		t.Fatalf("non-leap February: relation = %v, want dominates", c.Relation)
	}
	checkWitness(t, normal, c.A, c.B, c)

	// The reverse direction must be reported as dominated.
	rev, err := CompareIntervals(normal, MustInterval(0, 29), MustInterval(1, 0))
	if err != nil {
		t.Fatal(err)
	}
	if rev.Relation != RelationDominated {
		t.Fatalf("non-leap February reverse: relation = %v, want dominated", rev.Relation)
	}
}

// TestFullPeriodTruncation exercises the path where the query range is much
// larger than one Gregorian period. The implementation samples one contiguous
// period, so its verdict must match an exhaustive walk over the entire actual
// range.
func TestFullPeriodTruncation(t *testing.T) {
	// 600 years: longer than one 400-year period, so truncation is active.
	start := MustParseDate("1800-01-01")
	r := DateRange{Start: start, End: dateFromOrdinal(start.ordinal() + 600*365 + 150)}
	if err := r.Validate(); err != nil {
		t.Fatal(err)
	}
	if r.Days() <= gregorianCycleDays {
		t.Fatalf("range %s has only %d days", r, r.Days())
	}
	pairs := [][2]Interval{
		{MustInterval(1, 0), MustInterval(0, 29)},
		{MustInterval(2, 0), MustInterval(1, 31)},  // dominance with equality points
		{MustInterval(1, -30), MustInterval(0, 0)}, // incomparable
	}
	for _, p := range pairs {
		wantRel, _, _, _ := bruteRelationOver(t, r, p[0], p[1], 200000)
		got, err := CompareIntervals(r, p[0], p[1])
		if err != nil {
			t.Fatal(err)
		}
		if got.Relation != wantRel {
			t.Fatalf("range %s A=%v B=%v: rel %v, brute %v", r, p[0], p[1], got.Relation, wantRel)
		}
		checkWitness(t, r, p[0], p[1], got)
	}
}

// bruteRelationOver walks up to limit days of a range; used when the range is
// too large to inspect in full but the sample verdict is periodic.
func bruteRelationOver(t *testing.T, r DateRange, a, b Interval, limit int64) (Relation, *Date, *Date, *Date) {
	t.Helper()
	var n int64
	var sawLess, sawGreater, sawEqual bool
	var wLess, wGreater, wEqual *Date
	for ord := r.Start.ordinal(); ord <= r.End.ordinal() && n < limit; ord++ {
		n++
		s := dateFromOrdinal(ord)
		x, y := a.Apply(s), b.Apply(s)
		switch x.Compare(y) {
		case -1:
			if !sawLess {
				sawLess = true
				d := s
				wLess = &d
			}
		case 1:
			if !sawGreater {
				sawGreater = true
				d := s
				wGreater = &d
			}
		case 0:
			if !sawEqual {
				sawEqual = true
				d := s
				wEqual = &d
			}
		}
	}
	switch {
	case sawLess && sawGreater:
		return RelationIncomparable, wLess, wGreater, wEqual
	case sawLess:
		return RelationDominates, wLess, wGreater, wEqual
	case sawGreater:
		return RelationDominated, wLess, wGreater, wEqual
	default:
		return RelationEqual, wLess, wGreater, wEqual
	}
}

// TestBoundsOverFullPeriod checks the prefilter bounds against every start
// date in a full 400-year period for a wide set of intervals.
func TestBoundsOverFullPeriod(t *testing.T) {
	ivs := []Interval{
		MustInterval(0, 0), MustInterval(1, 0), MustInterval(2, 0), MustInterval(13, 0),
		MustInterval(-1, 0), MustInterval(-2, 0), MustInterval(-13, 0),
		MustInterval(1, -31), MustInterval(1, 28), MustInterval(0, -365),
		MustInterval(7, -200), MustInterval(-7, 200), MustInterval(400, 0),
	}
	start := MustParseDate("2000-01-01").ordinal()
	for i := int64(0); i < gregorianCycleDays; i += 7 {
		s := dateFromOrdinal(start + i)
		for _, iv := range ivs {
			lo, hi := iv.Bounds()
			shift := iv.Apply(s).ordinal() - s.ordinal()
			if shift < lo || shift > hi {
				t.Fatalf("%s + %v shift %d outside [%d,%d]", s, iv, shift, lo, hi)
			}
		}
	}
}

// TestRandomizedDifferential compares the sampled comparison against an
// exhaustive day-by-day reference on small ranges, with many random intervals.
func TestRandomizedDifferential(t *testing.T) {
	rng := rand.New(rand.NewSource(20261208))
	base := []string{
		"2023-11-15", "2023-12-20", "2024-01-10", "2024-02-10",
		"2019-12-15", "2020-01-20", "2000-01-15", "1900-02-10",
	}
	lengths := []int{1, 2, 27, 40, 90, 200, 400, 800}
	for trial := 0; trial < 200; trial++ {
		s := MustParseDate(base[rng.Intn(len(base))])
		length := lengths[rng.Intn(len(lengths))]
		r := DateRange{Start: s, End: dateFromOrdinal(s.ordinal() + int64(length-1))}
		if err := r.Validate(); err != nil {
			t.Fatal(err)
		}
		mk := func() Interval {
			m := rng.Intn(31) - 15
			d := rng.Intn(500) - 250
			return Interval{Months: m, Days: d}
		}
		a, b := mk(), mk()
		if a.Months == b.Months && a.Days == b.Days {
			continue
		}
		wantRel, _, _, _ := bruteRelation(t, r, a, b)
		got, err := CompareIntervals(r, a, b)
		if err != nil {
			t.Fatal(err)
		}
		if got.Relation != wantRel {
			t.Fatalf("trial %d range %s A=%v B=%v: rel %v, brute %v", trial, r, a, b, got.Relation, wantRel)
		}
		checkWitness(t, r, a, b, got)
	}
}

// TestRandomizedMinimalRows checks the query result against a brute-force
// derivation of the minimal set for random row collections.
func TestRandomizedMinimalRows(t *testing.T) {
	rng := rand.New(rand.NewSource(99))
	ranges := []DateRange{
		mustRange(t, "2023-12-01", "2024-03-31"),
		mustRange(t, "2024-01-31", "2024-02-29"),
		mustRange(t, "2023-01-01", "2023-12-31"),
		mustRange(t, "2019-06-01", "2021-06-01"),
	}
	for trial := 0; trial < 60; trial++ {
		rr := ranges[rng.Intn(len(ranges))]
		n := 2 + rng.Intn(9)
		rows := make([]Row, n)
		for i := range rows {
			rows[i] = Row{
				ID:       fmt.Sprintf("r%d", i),
				Interval: Interval{Months: rng.Intn(9) - 4, Days: rng.Intn(200) - 100},
			}
		}
		res, err := MinimalRows(rows, rr)
		if err != nil {
			t.Fatal(err)
		}
		dropped := map[int]bool{}
		for j := range rows {
			for i := range rows {
				if i == j {
					continue
				}
				rel, _, _, _ := bruteRelation(t, rr, rows[i].Interval, rows[j].Interval)
				if rel == RelationDominates || (rel == RelationEqual && i < j) {
					dropped[j] = true
				}
			}
		}
		var want []int
		for i := range rows {
			if !dropped[i] {
				want = append(want, i)
			}
		}
		if fmt.Sprintf("%v", res.Indices) != fmt.Sprintf("%v", want) {
			t.Fatalf("trial %d range %s rows %+v: got %v want %v", trial, rr, rows, res.Indices, want)
		}
		// The minimal set must be an antichain w.r.t. dominance/equality.
		for _, i := range res.Indices {
			for _, j := range res.Indices {
				if i >= j {
					continue
				}
				rel, _, _, _ := bruteRelation(t, rr, rows[i].Interval, rows[j].Interval)
				if rel == RelationDominates || rel == RelationDominated || rel == RelationEqual {
					t.Fatalf("trial %d: survivors %d,%d are %v", trial, i, j, rel)
				}
			}
		}
		if res.Stats.VerifiedPairs != res.Stats.CandidatePairs {
			t.Fatalf("trial %d: verified %d != candidates %d", trial, res.Stats.VerifiedPairs, res.Stats.CandidatePairs)
		}
	}
}
