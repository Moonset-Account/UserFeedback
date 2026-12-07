package mdinterval

import (
	"fmt"
	"sort"
)

// Interval limits keep every calculation inside int64 and make the documented
// prefilter bounds meaningful. They are deliberately much wider than any
// realistic query window.
const (
	MaxIntervalMonths  = 120000  // 10,000 years of whole months
	MaxIntervalDays    = 3660000 // 10,000 years of whole days
	gregorianCycleDays = 146097  // days in 400 proleptic Gregorian years
)

// Interval is a mixed interval made of whole months followed by whole days.
//
// An interval is applied to a start date s as
//
//	s.AddMonthsClamped(Months).AddDays(Days)
//
// The month step happens first. If the resulting month is too short, the day
// is clamped to the end of that month (for example, 2023-01-31 + 1 month is
// 2023-02-28). Only after that are the days added. Months are calendar months:
// no fixed day count is ever assumed for any month.
type Interval struct {
	Months int
	Days   int
}

// NewInterval validates and constructs an interval.
func NewInterval(months, days int) (Interval, error) {
	iv := Interval{Months: months, Days: days}
	if err := iv.Validate(); err != nil {
		return Interval{}, err
	}
	return iv, nil
}

// MustInterval is NewInterval with a panic on invalid input. It is meant for
// tests and static scripts.
func MustInterval(months, days int) Interval {
	iv, err := NewInterval(months, days)
	if err != nil {
		panic(err)
	}
	return iv
}

// Validate reports whether the interval is within the supported limits.
func (iv Interval) Validate() error {
	if iv.Months < -MaxIntervalMonths || iv.Months > MaxIntervalMonths {
		return fmt.Errorf("mdinterval: interval months %d outside [%d,%d]", iv.Months, -MaxIntervalMonths, MaxIntervalMonths)
	}
	if iv.Days < -MaxIntervalDays || iv.Days > MaxIntervalDays {
		return fmt.Errorf("mdinterval: interval days %d outside [%d,%d]", iv.Days, -MaxIntervalDays, MaxIntervalDays)
	}
	return nil
}

// String renders the interval as e.g. "2 months, -3 days".
func (iv Interval) String() string {
	return fmt.Sprintf("%d months, %d days", iv.Months, iv.Days)
}

// Apply moves start by the interval's whole months (clamped at month ends) and
// then by its whole days. start is expected to be a validated date; the result
// may lie outside [MinYear, MaxYear] because interval arithmetic is not
// restricted to the input range.
func (iv Interval) Apply(start Date) Date {
	return start.AddMonthsClamped(iv.Months).AddDays(iv.Days)
}

// Bounds returns conservative lower and upper bounds on the endpoint shift
// relative to the start date, valid for every possible start date. For a
// start s, Apply(s) always lies in [s+minShift, s+maxShift] in day-number
// terms. The bounds are used only to prefilter dominance candidates; they are
// never treated as a comparison result.
func (iv Interval) Bounds() (minShift, maxShift int64) {
	lo, hi := monthShiftBounds(iv.Months)
	// Whole days are an exact translation, so they shift both bounds equally.
	return lo + int64(iv.Days), hi + int64(iv.Days)
}

// monthShiftBounds returns safe bounds on the day-number shift produced by
// moving a start date by months whole months.
//
// The month move is a single calendar jump with at most one day-of-month clamp,
// in the destination month, and that clamp can remove at most 3 days (31 -> 28).
// The unclamped jump spans at least 28 and at most 31 days per month, so a
// conservative safe envelope is [28*|m|-3, 31*|m|] forward and its mirror
// backward. The envelope is intentionally a little loose: a wider bound can
// only admit extra prefilter candidates, which are then re-checked exactly. It
// can never hide a true dominator, which is the property that matters.
func monthShiftBounds(months int) (int64, int64) {
	a := int64(months)
	if a < 0 {
		a = -a
	}
	hi := 31 * a
	lo := 28*a - 3
	if lo < 0 {
		lo = 0
	}
	if months < 0 {
		return -hi, -lo
	}
	return lo, hi
}

// Start returns the interval's minimum shift as a safe lower bound.
func (iv Interval) startBound() int64 {
	lo, _ := iv.Bounds()
	return lo
}

// endBound returns the interval's maximum shift as a safe upper bound.
func (iv Interval) endBound() int64 {
	_, hi := iv.Bounds()
	return hi
}

// Relation is the four-way result of comparing two intervals over a start-date
// range.
type Relation int

const (
	// RelationEqual means every start date in the range yields the same
	// endpoint for both intervals.
	RelationEqual Relation = iota
	// RelationDominates means A's endpoint is less than or equal to B's for
	// every start date in the range, and strictly less for at least one.
	RelationDominates
	// RelationDominated is the strict reverse of RelationDominates.
	RelationDominated
	// RelationIncomparable means some start date has A < B and another has
	// A > B.
	RelationIncomparable
)

// String renders the relation.
func (r Relation) String() string {
	switch r {
	case RelationEqual:
		return "equal"
	case RelationDominates:
		return "dominates"
	case RelationDominated:
		return "dominated"
	case RelationIncomparable:
		return "incomparable"
	default:
		return fmt.Sprintf("relation(%d)", int(r))
	}
}

// Comparison is the result of comparing interval A with interval B over a
// range of legal start dates.
type Comparison struct {
	Relation Relation
	Range    DateRange
	A, B     Interval
	// WitnessLess is a start date in the range where A's endpoint is earlier
	// than B's, or nil when that never happens.
	WitnessLess *Date
	// WitnessGreater is a start date in the range where A's endpoint is later
	// than B's, or nil when that never happens.
	WitnessGreater *Date
	// WitnessEqual is a start date in the range where both endpoints coincide,
	// or nil when that never happens. It records that the dominance relation is
	// non-strict at that point.
	WitnessEqual *Date
}

// CompareIntervals compares A and B over every legal start date in r.
//
// The comparison is exact. A dominates B only when A's endpoint is less than
// or equal to B's endpoint for every start date in r; the all-equal case is
// reported separately as RelationEqual, and a pair with both orderings is
// reported as RelationIncomparable together with one start date for each
// ordering.
func CompareIntervals(r DateRange, a, b Interval) (Comparison, error) {
	if err := r.Validate(); err != nil {
		return Comparison{}, err
	}
	if err := a.Validate(); err != nil {
		return Comparison{}, fmt.Errorf("mdinterval: invalid interval A: %w", err)
	}
	if err := b.Validate(); err != nil {
		return Comparison{}, fmt.Errorf("mdinterval: invalid interval B: %w", err)
	}
	return compareIntervalsValidated(r, a, b), nil
}

func compareIntervalsValidated(r DateRange, a, b Interval) Comparison {
	return compareWithSample(r, a, b, sampleDates(r))
}

func compareWithSample(r DateRange, a, b Interval, sample []Date) Comparison {
	c := Comparison{Range: r, A: a, B: b}
	var sawLess, sawGreater, sawEqual bool
	var dLess, dGreater, dEqual Date
	for _, s := range sample {
		x := a.Apply(s)
		y := b.Apply(s)
		switch x.Compare(y) {
		case -1:
			if !sawLess {
				sawLess, dLess = true, s
			}
		case 1:
			if !sawGreater {
				sawGreater, dGreater = true, s
			}
		case 0:
			if !sawEqual {
				sawEqual, dEqual = true, s
			}
		}
	}
	switch {
	case sawLess && sawGreater:
		c.Relation = RelationIncomparable
		c.WitnessLess = &dLess
		c.WitnessGreater = &dGreater
	case sawLess:
		c.Relation = RelationDominates
		c.WitnessLess = &dLess
	case sawGreater:
		c.Relation = RelationDominated
		c.WitnessGreater = &dGreater
	default:
		c.Relation = RelationEqual
	}
	if sawEqual {
		c.WitnessEqual = &dEqual
	}
	return c
}

// sampleDates returns a set of start dates that is sufficient to evaluate any
// interval comparison exactly over r.
//
// Two facts make the sample exact:
//
//  1. Adding whole months without clamping preserves the day, and adding days
//     then advances by one day per day. So within one start month, for
//     day-of-month 1..28 both endpoints move in lockstep with the start date
//     and the difference between them is constant. Days 29, 30 and 31 can
//     clamp, so each of them is sampled separately.
//  2. For any interval I, Apply(s + 146097 days) = Apply(s) + 146097 days
//     because the Gregorian calendar repeats every 400 years. Hence the
//     difference between two endpoints is periodic with a 146097-day period.
//     If r spans at least one full period, a single contiguous period is
//     representative of every start date; otherwise the range itself is
//     enumerated at the two granularities above.
func sampleDates(r DateRange) []Date {
	startOrd := r.Start.ordinal()
	endOrd := r.End.ordinal()
	if endOrd-startOrd+1 >= gregorianCycleDays {
		endOrd = startOrd + gregorianCycleDays - 1
	}

	seen := make(map[int64]struct{})
	var dates []Date
	add := func(ord int64) {
		if ord < startOrd || ord > endOrd {
			return
		}
		if _, ok := seen[ord]; ok {
			return
		}
		seen[ord] = struct{}{}
		dates = append(dates, dateFromOrdinal(ord))
	}

	windowStart := dateFromOrdinal(startOrd)
	windowEnd := dateFromOrdinal(endOrd)
	y, m := windowStart.Year, windowStart.Month
	for {
		firstOrd := daysFromCivil(y, m, 1)
		monthDays := DaysInMonth(y, m)
		lastOrd := daysFromCivil(y, m, monthDays)
		lo := firstOrd
		if lo < startOrd {
			lo = startOrd
		}
		hi := lastOrd
		if hi > endOrd {
			hi = endOrd
		}
		if lo <= hi {
			loDate := dateFromOrdinal(lo)
			// One representative covers every in-window day of month 1..28
			// because the endpoint difference is constant there.
			if loDate.Day <= 28 {
				add(lo)
			}
			// Month-end clamps can change behaviour separately on days 29..31.
			for d := 29; d <= monthDays; d++ {
				ord := daysFromCivil(y, m, d)
				if ord >= lo && ord <= hi {
					add(ord)
				}
			}
			add(hi)
		}
		if y == windowEnd.Year && m == windowEnd.Month {
			break
		}
		m++
		if m > 12 {
			m = 1
			y++
		}
	}
	sort.Slice(dates, func(i, j int) bool { return dates[i].ordinal() < dates[j].ordinal() })
	return dates
}

// Row is a labelled interval participating in a minimal-row-set query.
type Row struct {
	ID       string
	Interval Interval
}

// NewRow validates and constructs a row.
func NewRow(id string, months, days int) (Row, error) {
	iv, err := NewInterval(months, days)
	if err != nil {
		return Row{}, fmt.Errorf("mdinterval: row %q: %w", id, err)
	}
	return Row{ID: id, Interval: iv}, nil
}

// MustRow is NewRow with a panic on invalid input.
func MustRow(id string, months, days int) Row {
	r, err := NewRow(id, months, days)
	if err != nil {
		panic(err)
	}
	return r
}

// QueryStats records how much work a minimal-row-set query did.
type QueryStats struct {
	// CandidatePairs is the number of ordered pairs (i, j), i != j, admitted
	// by the index prefilter.
	CandidatePairs int
	// VerifiedPairs is the number of those pairs re-checked with the exact
	// comparison. It equals CandidatePairs: prefilter hits are never trusted
	// on their own.
	VerifiedPairs int
	// DominatingPairs is how many exact re-checks found strict dominance.
	DominatingPairs int
	// EqualPairs is how many exact re-checks found range-restricted equality.
	EqualPairs int
}

// MinimalResult is the outcome of MinimalRows.
type MinimalResult struct {
	// Indices are the input indices of the rows in the minimal set, in input
	// order.
	Indices []int
	// DominatedBy maps a dropped row index to the index of a row that strictly
	// dominates it, or to the earlier index of an equal row.
	DominatedBy map[int]int
	// Stats reports prefilter and verification activity.
	Stats QueryStats
}

// IntervalIndex is the conservative prefilter used by MinimalRows. It orders
// intervals by the smallest endpoint shift they can produce.
//
// The prefilter is sound but not exact: if A dominates B then A's minimum
// shift must not exceed B's maximum shift, so every real dominator is offered
// as a candidate. The converse does not hold, which is exactly why every
// offered candidate is re-checked by CompareIntervals. In particular the index
// never orders by Months alone: an interval with more months can still land
// earlier because whole months vary in length.
type IntervalIndex struct {
	entries []indexEntry
}

type indexEntry struct {
	rowIndex int
	minShift int64
	maxShift int64
}

// NewIntervalIndex builds an index over intervals. The slice is not modified.
func NewIntervalIndex(intervals []Interval) *IntervalIndex {
	entries := make([]indexEntry, len(intervals))
	for i, iv := range intervals {
		entries[i] = indexEntry{rowIndex: i, minShift: iv.startBound(), maxShift: iv.endBound()}
	}
	sort.SliceStable(entries, func(i, j int) bool {
		if entries[i].minShift != entries[j].minShift {
			return entries[i].minShift < entries[j].minShift
		}
		if entries[i].maxShift != entries[j].maxShift {
			return entries[i].maxShift < entries[j].maxShift
		}
		return entries[i].rowIndex < entries[j].rowIndex
	})
	return &IntervalIndex{entries: entries}
}

// Candidates returns every row index that could possibly dominate a row whose
// endpoint shift can be as large as maxShift. The result is a superset of the
// true dominators and must be verified.
func (ix *IntervalIndex) Candidates(maxShift int64) []int {
	var out []int
	for _, e := range ix.entries {
		if e.minShift > maxShift {
			break
		}
		out = append(out, e.rowIndex)
	}
	return out
}

// MinimalRows returns the minimal non-dominated row set for the query range.
//
// Row i dominates row j when interval i is less than or equal to interval j for
// every start date in r and strictly less at least once. A row is dropped when
// another row dominines it; when several rows compare equal over r, only the
// earliest one is kept. The index prefilter produces candidate dominators and
// every candidate is then verified exactly over r.
func MinimalRows(rows []Row, r DateRange) (MinimalResult, error) {
	if err := r.Validate(); err != nil {
		return MinimalResult{}, err
	}
	intervals := make([]Interval, len(rows))
	for i, row := range rows {
		if err := row.Interval.Validate(); err != nil {
			return MinimalResult{}, fmt.Errorf("mdinterval: row %d (%q): %w", i, row.ID, err)
		}
		intervals[i] = row.Interval
	}

	ix := NewIntervalIndex(intervals)
	sample := sampleDates(r)
	res := MinimalResult{DominatedBy: make(map[int]int)}
	for j := range intervals {
		_, maxJ := intervals[j].Bounds()
		dropped := false
		for _, i := range ix.Candidates(maxJ) {
			if i == j {
				continue
			}
			res.Stats.CandidatePairs++
			c := compareWithSample(r, intervals[i], intervals[j], sample)
			res.Stats.VerifiedPairs++
			switch c.Relation {
			case RelationDominates:
				res.Stats.DominatingPairs++
				res.DominatedBy[j] = i
				dropped = true
			case RelationEqual:
				res.Stats.EqualPairs++
				if i < j {
					res.DominatedBy[j] = i
					dropped = true
				}
			}
			if dropped {
				break
			}
		}
	}

	res.Indices = make([]int, 0, len(intervals))
	for i := range intervals {
		if _, dropped := res.DominatedBy[i]; !dropped {
			res.Indices = append(res.Indices, i)
		}
	}
	return res, nil
}
