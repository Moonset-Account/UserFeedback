package mdinterval

import (
	"fmt"
	"sort"
	"testing"
	"time"
)

func mustRange(t *testing.T, a, b string) DateRange {
	t.Helper()
	r, err := NewDateRange(MustParseDate(a), MustParseDate(b))
	if err != nil {
		t.Fatalf("NewDateRange(%s,%s): %v", a, b, err)
	}
	return r
}

// bruteRelation evaluates the relation over every single day of the range. It
// is an independent reference used only by the tests.
func bruteRelation(t *testing.T, r DateRange, a, b Interval) (rel Relation, wLess, wGreater, wEqual *Date) {
	t.Helper()
	var sawLess, sawGreater, sawEqual bool
	for ord := r.Start.ordinal(); ord <= r.End.ordinal(); ord++ {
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
		rel = RelationIncomparable
	case sawLess:
		rel = RelationDominates
	case sawGreater:
		rel = RelationDominated
	default:
		rel = RelationEqual
	}
	return rel, wLess, wGreater, wEqual
}

func checkWitness(t *testing.T, r DateRange, a, b Interval, c Comparison) {
	t.Helper()
	if c.WitnessLess != nil {
		if !r.Contains(*c.WitnessLess) {
			t.Fatalf("WitnessLess %s outside range %s", c.WitnessLess, r)
		}
		if !(a.Apply(*c.WitnessLess).Compare(b.Apply(*c.WitnessLess)) < 0) {
			t.Fatalf("WitnessLess %s does not satisfy A<B", c.WitnessLess)
		}
	}
	if c.WitnessGreater != nil {
		if !r.Contains(*c.WitnessGreater) {
			t.Fatalf("WitnessGreater %s outside range %s", c.WitnessGreater, r)
		}
		if !(a.Apply(*c.WitnessGreater).Compare(b.Apply(*c.WitnessGreater)) > 0) {
			t.Fatalf("WitnessGreater %s does not satisfy A>B", c.WitnessGreater)
		}
	}
	if c.WitnessEqual != nil {
		if !r.Contains(*c.WitnessEqual) {
			t.Fatalf("WitnessEqual %s outside range %s", c.WitnessEqual, r)
		}
		if a.Apply(*c.WitnessEqual).Compare(b.Apply(*c.WitnessEqual)) != 0 {
			t.Fatalf("WitnessEqual %s does not satisfy A==B", c.WitnessEqual)
		}
	}
}

func TestCalendarPrimitives(t *testing.T) {
	cases := []struct {
		start  string
		months int
		days   int
		want   string
	}{
		{"2023-01-31", 1, 0, "2023-02-28"}, // clamp at short month end
		{"2024-01-31", 1, 0, "2024-02-29"}, // leap-year clamp
		{"2023-03-31", 1, 0, "2023-04-30"}, // 30-day month clamp
		{"2023-08-31", 1, 0, "2023-09-30"},
		{"2023-11-30", 1, 0, "2023-12-30"},
		{"2023-12-31", 1, 0, "2024-01-31"},
		{"2023-02-28", -1, 0, "2023-01-28"},
		{"2023-03-31", -1, 0, "2023-02-28"}, // negative clamp
		{"2023-01-31", 1, 1, "2023-03-01"},  // days after clamping
		{"2024-02-29", 0, 1, "2024-03-01"},  // across leap day
		{"2023-02-28", 0, 1, "2023-03-01"},
		{"2023-12-31", 0, 1, "2024-01-01"},
		{"2024-02-29", 12, 0, "2025-02-28"}, // anniversary clamps in non-leap year
		{"2023-02-28", 12, 0, "2024-02-28"},
	}
	for _, c := range cases {
		got := MustInterval(c.months, c.days).Apply(MustParseDate(c.start))
		if got.String() != c.want {
			t.Errorf("%s + %dm%dd = %s, want %s", c.start, c.months, c.days, got, c.want)
		}
	}
}

func TestMonthLengthsAreCalendarNotFixed(t *testing.T) {
	// The same 1-month interval produces different shifts depending on the
	// starting month; a fixed 30-day month model would get these wrong.
	start := MustParseDate("2023-02-15")
	oneMonth := MustInterval(1, 0).Apply(start)
	shift := oneMonth.ordinal() - start.ordinal()
	if shift != 28 {
		t.Fatalf("Feb 2023 + 1 month shifts %d days, want 28", shift)
	}
	start = MustParseDate("2023-03-15")
	oneMonth = MustInterval(1, 0).Apply(start)
	shift = oneMonth.ordinal() - start.ordinal()
	if shift != 31 {
		t.Fatalf("Mar 2023 + 1 month shifts %d days, want 31", shift)
	}
}

func TestLeapYearFeb(t *testing.T) {
	if DaysInMonth(2024, 2) != 29 || DaysInMonth(2023, 2) != 28 || DaysInMonth(1900, 2) != 28 || DaysInMonth(2000, 2) != 29 {
		t.Fatalf("leap-year handling wrong")
	}
	// 1 month vs 29 days: on a normal Feb the month jump is 28 days (A<B), on
	// a leap Feb it is 29 (equal), and on 31-day months it is 31 (A>B). A range
	// that spans a normal and a leap February therefore yields incomparability.
	r := mustRange(t, "2023-01-01", "2024-04-30")
	c, err := CompareIntervals(r, MustInterval(1, 0), MustInterval(0, 29))
	if err != nil {
		t.Fatal(err)
	}
	if c.Relation != RelationIncomparable {
		t.Fatalf("relation = %v, want incomparable", c.Relation)
	}
	checkWitness(t, r, c.A, c.B, c)
}

func TestDominanceWithNonStrictEquality(t *testing.T) {
	r := mustRange(t, "2023-01-01", "2023-12-31")
	// 2 whole months vs 1 month + 31 days. The 2-month jump spans 59..62 days
	// and the 1-month jump + 31 spans the same 59..62, so A never exceeds B yet
	// equals B on some starts. That is dominance with a non-strict witness.
	c, err := CompareIntervals(r, MustInterval(2, 0), MustInterval(1, 31))
	if err != nil {
		t.Fatal(err)
	}
	wantRel, _, _, wantEqual := bruteRelation(t, r, c.A, c.B)
	if c.Relation != wantRel {
		t.Fatalf("relation = %v, brute force says %v", c.Relation, wantRel)
	}
	if c.Relation != RelationDominates {
		t.Fatalf("expected dominance for 2m vs 1m+31d, got %v", c.Relation)
	}
	if wantEqual == nil || c.WitnessEqual == nil {
		t.Fatalf("expected a non-strict equality witness, got %v", c.WitnessEqual)
	}
	checkWitness(t, r, c.A, c.B, c)

	rev, err := CompareIntervals(r, MustInterval(1, 31), MustInterval(2, 0))
	if err != nil {
		t.Fatal(err)
	}
	if rev.Relation != RelationDominated {
		t.Fatalf("reverse relation = %v, want dominated", rev.Relation)
	}
}

func TestEqualIntervals(t *testing.T) {
	r := mustRange(t, "2024-01-01", "2024-06-30")
	c, err := CompareIntervals(r, MustInterval(1, 5), MustInterval(1, 5))
	if err != nil {
		t.Fatal(err)
	}
	if c.Relation != RelationEqual {
		t.Fatalf("relation = %v, want equal", c.Relation)
	}
	if c.WitnessEqual == nil || c.WitnessLess != nil || c.WitnessGreater != nil {
		t.Fatalf("unexpected witnesses for equal intervals")
	}
}

func TestIncomparableWitnessesReproduce(t *testing.T) {
	r := mustRange(t, "2023-01-15", "2023-02-28")
	c, err := CompareIntervals(r, MustInterval(1, 0), MustInterval(0, 29))
	if err != nil {
		t.Fatal(err)
	}
	if c.Relation != RelationIncomparable {
		t.Fatalf("relation = %v, want incomparable", c.Relation)
	}
	checkWitness(t, r, c.A, c.B, c)
	// Explicit expectations: on 2023-01-15 the month jump is 31 days (>29),
	// on 2023-02-15 it is 28 days (<29).
	if c.WitnessGreater == nil || !r.Contains(MustParseDate("2023-01-15")) {
		t.Fatal("range should contain 2023-01-15")
	}
	if a := c.A.Apply(MustParseDate("2023-01-15")); a.Compare(c.B.Apply(MustParseDate("2023-01-15"))) <= 0 {
		t.Fatalf("expected A>B on 2023-01-15, got A=%s B=%s", a, c.B.Apply(MustParseDate("2023-01-15")))
	}
}

func TestCompareMatchesBruteForceOverSmallRanges(t *testing.T) {
	ranges := []DateRange{
		mustRange(t, "2023-12-01", "2024-03-31"),
		mustRange(t, "2024-01-31", "2024-03-01"),
		mustRange(t, "2023-01-01", "2023-12-31"),
		mustRange(t, "2019-12-01", "2020-03-31"),
		mustRange(t, "1900-01-01", "1901-12-31"),
		mustRange(t, "1999-12-01", "2000-03-01"),
		mustRange(t, "2024-02-01", "2024-02-29"),
		mustRange(t, "2023-01-29", "2023-03-02"),
	}
	intervals := []Interval{
		MustInterval(0, 0), MustInterval(0, 1), MustInterval(0, 28), MustInterval(0, 29),
		MustInterval(0, 30), MustInterval(0, 31), MustInterval(0, 32), MustInterval(0, 365),
		MustInterval(0, -29), MustInterval(0, -31),
		MustInterval(1, 0), MustInterval(1, 1), MustInterval(1, -1), MustInterval(1, -3),
		MustInterval(1, -30), MustInterval(1, -31), MustInterval(1, 28), MustInterval(1, 29),
		MustInterval(2, 0), MustInterval(2, -1), MustInterval(2, -62), MustInterval(2, 200),
		MustInterval(-1, 0), MustInterval(-1, 5), MustInterval(-2, 0), MustInterval(-3, 40),
		MustInterval(12, 0), MustInterval(13, -1), MustInterval(-12, 0), MustInterval(0, -365),
	}
	checked := 0
	for _, r := range ranges {
		for _, a := range intervals {
			for _, b := range intervals {
				wantRel, _, _, _ := bruteRelation(t, r, a, b)
				got, err := CompareIntervals(r, a, b)
				if err != nil {
					t.Fatalf("CompareIntervals: %v", err)
				}
				checked++
				if got.Relation != wantRel {
					t.Fatalf("range %s A=%v B=%v: relation %v, want %v", r, a, b, got.Relation, wantRel)
				}
				checkWitness(t, r, a, b, got)
			}
		}
	}
	if checked == 0 {
		t.Fatal("no comparisons checked")
	}
	t.Logf("checked %d interval pairs against brute force", checked)
}

func TestCompareMatchesBruteForceOverFullPeriod(t *testing.T) {
	// A 400-year Gregorian period contains every calendar configuration. The
	// sample-based comparison must agree with an exhaustive day-by-day walk of
	// the same window.
	r := mustRange(t, "2000-01-01", "2000-12-31")
	r.End = dateFromOrdinal(r.Start.ordinal() + gregorianCycleDays - 1)
	pairs := [][2]Interval{
		{MustInterval(1, 0), MustInterval(0, 29)},
		{MustInterval(1, -30), MustInterval(0, 0)},
		{MustInterval(13, 0), MustInterval(0, 395)},
	}
	for _, p := range pairs {
		wantRel, _, _, _ := bruteRelation(t, r, p[0], p[1])
		got, err := CompareIntervals(r, p[0], p[1])
		if err != nil {
			t.Fatal(err)
		}
		if got.Relation != wantRel {
			t.Fatalf("A=%v B=%v: relation %v, want %v", p[0], p[1], got.Relation, wantRel)
		}
		checkWitness(t, r, p[0], p[1], got)
	}
}

func TestComparePreservesPeriodicity(t *testing.T) {
	// The Gregorian calendar repeats every 400 years, so an interval's day
	// shift from s must equal its shift from s+400y (which has the same month,
	// day and leap status).
	starts := MustParseDateList("2023-01-31", "2024-02-29", "2023-02-15", "2023-03-31", "2000-02-29")
	ivs := []Interval{
		MustInterval(1, 0), MustInterval(1, -30), MustInterval(-13, 5), MustInterval(0, 400),
		MustInterval(25, 17),
	}
	for _, s := range starts {
		for _, iv := range ivs {
			shift := iv.Apply(s).ordinal() - s.ordinal()
			later := dateFromOrdinal(s.ordinal() + gregorianCycleDays)
			shiftLater := iv.Apply(later).ordinal() - later.ordinal()
			if shift != shiftLater {
				t.Fatalf("%s + %v shift %d, but +400y shift %d", s, iv, shift, shiftLater)
			}
		}
	}
}

func TestErrors(t *testing.T) {
	if _, err := ParseDate("2023-02-30"); err == nil {
		t.Errorf("expected error for 2023-02-30")
	}
	if _, err := ParseDate("2023-13-01"); err == nil {
		t.Errorf("expected error for month 13")
	}
	if _, err := ParseDate("23-01-01"); err == nil {
		t.Errorf("expected error for short year")
	}
	if _, err := NewDateRange(MustParseDate("2023-05-01"), MustParseDate("2023-04-01")); err == nil {
		t.Errorf("expected reversed range error")
	}
	if _, err := NewInterval(MaxIntervalMonths+1, 0); err == nil {
		t.Errorf("expected out-of-range months error")
	}
	if _, err := NewInterval(0, MaxIntervalDays+1); err == nil {
		t.Errorf("expected out-of-range days error")
	}
	if _, err := CompareIntervals(mustRange(t, "2023-01-01", "2023-12-31"), Interval{Months: 0, Days: MaxIntervalDays + 1}, Interval{}); err == nil {
		t.Errorf("expected invalid interval A error")
	}
	if _, err := MinimalRows([]Row{{ID: "x", Interval: Interval{Months: 999999, Days: 0}}}, mustRange(t, "2023-01-01", "2023-12-31")); err == nil {
		t.Errorf("expected invalid row error")
	}
}

func TestBoundsAreSound(t *testing.T) {
	// For every legal start across a leap year, the actual shift must lie
	// inside Bounds.
	ivs := []Interval{
		MustInterval(0, 0), MustInterval(1, 0), MustInterval(1, -31), MustInterval(1, -30),
		MustInterval(-1, 0), MustInterval(-2, 40), MustInterval(13, 400), MustInterval(-13, -400),
	}
	for ord := MustParseDate("2019-01-01").ordinal(); ord <= MustParseDate("2021-12-31").ordinal(); ord++ {
		s := dateFromOrdinal(ord)
		for _, iv := range ivs {
			lo, hi := iv.Bounds()
			shift := iv.Apply(s).ordinal() - s.ordinal()
			if shift < lo || shift > hi {
				t.Fatalf("%s + %v shift %d outside bounds [%d,%d]", s, iv, shift, lo, hi)
			}
		}
	}
}

func TestIndexNeverHidesDominator(t *testing.T) {
	r := mustRange(t, "2023-01-01", "2024-12-31")
	intervals := []Interval{
		MustInterval(0, 59), MustInterval(1, 28), MustInterval(2, 0),
		MustInterval(-1, 90), MustInterval(1, -1), MustInterval(0, 31),
		MustInterval(3, -90), MustInterval(1, 29), MustInterval(0, 28),
	}
	ix := NewIntervalIndex(intervals)
	for _, b := range intervals {
		_, maxB := b.Bounds()
		cands := ix.Candidates(maxB)
		seen := make(map[int]bool)
		for _, i := range cands {
			seen[i] = true
		}
		for i, a := range intervals {
			c, err := CompareIntervals(r, a, b)
			if err != nil {
				t.Fatal(err)
			}
			if c.Relation == RelationDominates && !seen[i] {
				t.Fatalf("index omitted true dominator %d (%v) for %v", i, a, b)
			}
		}
	}
}

func TestIndexObjectivelyAdmitsNonDominators(t *testing.T) {
	// (1,-30) and (0,0) are incomparable but the conservative prefilter still
	// offers (1,-30) as a candidate for (0,0). The query must re-check it, and
	// the stats must show candidate pairs exceeding real dominances.
	r := mustRange(t, "2023-01-15", "2023-12-31")
	rows := []Row{
		MustRow("zero", 0, 0),
		MustRow("oneMonthMinus30", 1, -30),
	}
	res, err := MinimalRows(rows, r)
	if err != nil {
		t.Fatal(err)
	}
	if res.Stats.CandidatePairs == 0 {
		t.Fatalf("expected candidates")
	}
	if res.Stats.VerifiedPairs != res.Stats.CandidatePairs {
		t.Fatalf("verified %d != candidates %d", res.Stats.VerifiedPairs, res.Stats.CandidatePairs)
	}
	if res.Stats.CandidatePairs <= res.Stats.DominatingPairs+res.Stats.EqualPairs {
		t.Fatalf("expected prefilter over-admission, stats = %+v", res.Stats)
	}
	if len(res.Indices) != 2 {
		t.Fatalf("incomparable rows should both survive, got indices %v", res.Indices)
	}
}

func TestMinimalRowsMatchesBruteForce(t *testing.T) {
	ranges := []DateRange{
		mustRange(t, "2023-01-15", "2023-03-15"),
		mustRange(t, "2024-01-01", "2024-12-31"),
	}
	rowSets := [][]Row{
		{
			MustRow("m1d0", 1, 0),
			MustRow("m2d0", 2, 0),
			MustRow("m3d0", 3, 0),
			MustRow("d29", 0, 29),
			MustRow("d30", 0, 30),
			MustRow("d31", 0, 31),
			MustRow("dupM1", 1, 0),
			MustRow("m1dNeg1", 1, -1),
		},
		{
			MustRow("a", 0, 100),
			MustRow("b", 3, 0),
			MustRow("c", 2, 35),
			MustRow("d", -1, 130),
			MustRow("e", 0, 90),
			MustRow("f", 0, 0),
			MustRow("g", 4, -100),
		},
	}
	for _, rows := range rowSets {
		for _, rr := range ranges {
			res, err := MinimalRows(rows, rr)
			if err != nil {
				t.Fatal(err)
			}
			// Reference: a row is dropped if another strictly dominates it,
			// or an earlier-indexed row compares equal over the range.
			dropped := make(map[int]bool)
			for j := range rows {
				for i := range rows {
					if i == j {
						continue
					}
					want, _, _, _ := bruteRelation(t, rr, rows[i].Interval, rows[j].Interval)
					if want == RelationDominates || (want == RelationEqual && i < j) {
						dropped[j] = true
					}
				}
			}
			var wantIdx []int
			for i := range rows {
				if !dropped[i] {
					wantIdx = append(wantIdx, i)
				}
			}
			gotIdx := append([]int(nil), res.Indices...)
			sort.Ints(gotIdx)
			if fmt.Sprintf("%v", gotIdx) != fmt.Sprintf("%v", wantIdx) {
				t.Fatalf("range %s: minimal indices %v, want %v (rows %+v)", rr, gotIdx, wantIdx, rows)
			}
			var checked int
			for _, i := range res.Indices {
				for _, j := range res.Indices {
					if i >= j {
						continue
					}
					rel, _, _, _ := bruteRelation(t, rr, rows[i].Interval, rows[j].Interval)
					if rel == RelationDominates || rel == RelationDominated || rel == RelationEqual {
						t.Fatalf("minimal set still holds %v pair %d,%d", rel, i, j)
					}
					checked++
				}
			}
			t.Logf("range %s kept %v, checked %d survivor pairs", rr, res.Indices, checked)
		}
	}
}

func TestMinimalRowsDropsAndOrdersAcrossLeap(t *testing.T) {
	r := mustRange(t, "2019-06-01", "2021-06-01")
	rows := []Row{
		MustRow("oneMonthPlusTwentyEight", 1, 28), // 56..59 days
		MustRow("twoMonths", 2, 0),                // 59..62 days
		MustRow("dominatedLate", 2, 60),           // 119..122 days
		MustRow("incomparableA", 1, 0),            // 28..31 days
		MustRow("incomparableB", 0, 29),           // 29 days
		MustRow("huge", 4, 0),                     // 112..124 days
	}
	res, err := MinimalRows(rows, r)
	if err != nil {
		t.Fatal(err)
	}
	// 1m (28..31) is the smallest interval here, so it dominates every row
	// except the genuinely incomparable 29-day row.
	if res.DominatedBy[0] != 3 || res.DominatedBy[1] != 3 || res.DominatedBy[2] != 3 || res.DominatedBy[5] != 3 {
		t.Fatalf("expected 1m to dominate all but the 29-day row, result %+v", res)
	}
	// Across normal and leap February starts, 1 month (28 or 31 days over Jan/Feb
	// ranges) and 29 days disagree in both directions, so both survive.
	if _, ok := res.DominatedBy[3]; ok {
		t.Fatalf("incomparableA should survive, result %+v", res)
	}
	if _, ok := res.DominatedBy[4]; ok {
		t.Fatalf("incomparableB should survive, result %+v", res)
	}
	if len(res.Indices) != 2 || res.Indices[0] != 3 || res.Indices[1] != 4 {
		t.Fatalf("minimal indices = %v, want [3 4]", res.Indices)
	}
	// Every survivor pair must be incomparable under brute force.
	rel, _, _, _ := bruteRelation(t, r, rows[3].Interval, rows[4].Interval)
	if rel != RelationIncomparable {
		t.Fatalf("survivor pair 3,4 is %v, want incomparable", rel)
	}
}

func TestQueryPerformanceSanity(t *testing.T) {
	// 2000-day range with many rows must not degenerate into a full day-by-day
	// walk; this test mainly guards against accidental O(days) behaviour.
	rows := make([]Row, 0, 64)
	for i := 0; i < 64; i++ {
		rows = append(rows, MustRow(fmt.Sprintf("r%d", i), i%25, i*3-100))
	}
	start := time.Now()
	if _, err := MinimalRows(rows, mustRange(t, "2020-01-01", "2026-06-30")); err != nil {
		t.Fatal(err)
	}
	if d := time.Since(start); d > 5*time.Second {
		t.Fatalf("query took %v, too slow", d)
	}
}
