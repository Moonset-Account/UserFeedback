// Package rangesketch maintains exact, mergeable and retractable statistics
// over integer intervals on a small, known domain.
//
// Every non-NULL row is normalised to a half-open integer interval [lo, hi)
// inside the domain [0, Domain]. The sketch keeps an exact joint histogram of
// (lo, hi) pairs, so two data sets with identical left/right marginal
// distributions but different pairings are distinguished. NULL rows and
// explicitly empty ranges are counted separately: NULL is "unknown" for every
// relation, while an empty range is known to relate to nothing.
package rangesketch

import (
	"errors"
	"math"
)

// MaxDomain bounds the domain size that a Sketch may be created with. The
// dense joint histogram uses 8*(Domain+1)^2 bytes; the cap keeps a single
// sketch at a few megabytes.
const MaxDomain = 1024

var (
	// ErrDomainSize is returned by NewSketch when domain is outside [1, MaxDomain].
	ErrDomainSize = errors.New("rangesketch: domain size must be in [1, MaxDomain]")
	// ErrDomainMismatch is returned when merging or retracting sketches with different domains.
	ErrDomainMismatch = errors.New("rangesketch: sketch domains differ")
	// ErrNullQuery is returned when a NULL row is used as a query.
	ErrNullQuery = errors.New("rangesketch: query is NULL")
	// ErrEmptyQuery is returned when a query normalises to an empty range.
	ErrEmptyQuery = errors.New("rangesketch: query range is empty")
	// ErrOutOfDomain is returned for out-of-domain or empty explicit intervals.
	ErrOutOfDomain = errors.New("rangesketch: interval must be non-empty and inside [0, domain]")
	// ErrNilSketch is returned when Merge or Retract receives nil.
	ErrNilSketch = errors.New("rangesketch: nil sketch")
	// ErrUnderflow is returned when a retraction would make any count negative.
	// The target sketch is left unchanged in that case.
	ErrUnderflow = errors.New("rangesketch: retraction would make a count negative")
)

// Bound is one raw end of an interval. Infinity marks an unbounded end
// (-infinity for the low end, +infinity for the high end). For a bounded end,
// Inclusive distinguishes closed (value included) from open (value excluded).
// For integer domains an open low end at v means lo = v+1 and an open high end
// at v means hi = v.
type Bound struct {
	Infinity  bool
	Value     int
	Inclusive bool
}

// Unbounded returns an unbounded interval end.
func Unbounded() Bound { return Bound{Infinity: true} }

// Include returns a closed (inclusive) interval end at v.
func Include(v int) Bound { return Bound{Value: v, Inclusive: true} }

// Exclude returns an open (exclusive) interval end at v.
func Exclude(v int) Bound { return Bound{Value: v, Inclusive: false} }

// Row is one input row: NULL, an explicitly empty range, or an interval
// described by raw bounds. Null and Empty take precedence over the bounds.
type Row struct {
	Null  bool
	Empty bool
	Low   Bound
	High  Bound
}

// NullRow returns a NULL row (unknown).
func NullRow() Row { return Row{Null: true} }

// EmptyRow returns an explicitly empty range.
func EmptyRow() Row { return Row{Empty: true} }

// PointRow returns the single point v, mathematically [v, v].
func PointRow(v int) Row { return Row{Low: Include(v), High: Include(v)} }

// ClosedInterval returns [lo, hi].
func ClosedInterval(lo, hi int) Row { return Row{Low: Include(lo), High: Include(hi)} }

// OpenInterval returns (lo, hi).
func OpenInterval(lo, hi int) Row { return Row{Low: Exclude(lo), High: Exclude(hi)} }

// ClosedOpenInterval returns [lo, hi).
func ClosedOpenInterval(lo, hi int) Row { return Row{Low: Include(lo), High: Exclude(hi)} }

// OpenClosedInterval returns (lo, hi].
func OpenClosedInterval(lo, hi int) Row { return Row{Low: Exclude(lo), High: Include(hi)} }

// AtLeast returns [lo, +infinity).
func AtLeast(lo int) Row { return Row{Low: Include(lo), High: Unbounded()} }

// AtMost returns (-infinity, hi].
func AtMost(hi int) Row { return Row{Low: Unbounded(), High: Include(hi)} }

// Kind classifies a normalised row.
type Kind int

const (
	// KindNull is a NULL row: its relations are unknown.
	KindNull Kind = iota
	// KindEmpty is a known empty range: it relates to nothing.
	KindEmpty
	// KindInterval is a non-empty half-open integer interval [Low, High).
	KindInterval
)

// Normalized is the canonical form of a row on the integer domain.
// Low and High are meaningful only for KindInterval.
type Normalized struct {
	Kind Kind
	Low  int
	High int
}

// Counts summarises the rows held by a sketch.
type Counts struct {
	Null      int64 // unknown rows
	Empty     int64 // known empty ranges
	Intervals int64 // non-empty normalised intervals
}

// RelationCount reports one relation between the query and the stored rows.
// Known is the exact number of rows whose interval satisfies the relation;
// Unknown is the number of NULL rows, whose relation cannot be determined.
type RelationCount struct {
	Known   int64
	Unknown int64
}

// QueryResult holds the three required relation counts for one query range.
type QueryResult struct {
	// Intersects: rows whose interval intersects the query range.
	Intersects RelationCount
	// Containing: rows that contain the query range.
	Containing RelationCount
	// Contained: rows contained in the query range.
	Contained RelationCount
}

// Sketch is an exact interval statistics structure over [0, Domain].
//
// It stores a dense (Domain+1)x(Domain+1) joint histogram of normalised
// (lo, hi) pairs. All counts are exact; the histogram preserves the pairing
// between left and right endpoints. Sketch is not safe for concurrent use
// without external synchronisation.
type Sketch struct {
	domain int
	width  int
	cells  []int64 // width*width, index lo*width+hi
	prefix []int64 // lazily rebuilt (domain+2)^2 summed-area table

	null  int64
	empty int64
	total int64
}

// NewSketch creates an empty sketch whose integer domain is [0, domain].
func NewSketch(domain int) (*Sketch, error) {
	if domain < 1 || domain > MaxDomain {
		return nil, ErrDomainSize
	}
	w := domain + 1
	return &Sketch{
		domain: domain,
		width:  w,
		cells:  make([]int64, w*w),
	}, nil
}

// Domain returns the inclusive upper endpoint of the domain.
func (s *Sketch) Domain() int { return s.domain }

// Normalize maps a raw row onto the integer domain:
//
//   - NULL stays NULL;
//   - an explicitly empty row, or a range that is empty after normalisation,
//     becomes KindEmpty;
//   - a low end at v open becomes v+1, closed stays v, unbounded becomes 0;
//   - a high end at v open stays v, closed becomes v+1, unbounded becomes Domain;
//   - both ends are clamped to [0, Domain].
func (s *Sketch) Normalize(row Row) Normalized {
	if row.Null {
		return Normalized{Kind: KindNull}
	}
	if row.Empty {
		return Normalized{Kind: KindEmpty}
	}
	d := int64(s.domain)
	var lo int64
	switch {
	case row.Low.Infinity:
		lo = 0
	case row.Low.Inclusive:
		lo = int64(row.Low.Value)
	default:
		lo = inc(int64(row.Low.Value))
	}
	var hi int64
	switch {
	case row.High.Infinity:
		hi = d
	case row.High.Inclusive:
		hi = inc(int64(row.High.Value))
	default:
		hi = int64(row.High.Value)
	}
	if lo < 0 {
		lo = 0
	} else if lo > d {
		lo = d
	}
	if hi < 0 {
		hi = 0
	} else if hi > d {
		hi = d
	}
	if lo >= hi {
		return Normalized{Kind: KindEmpty}
	}
	return Normalized{Kind: KindInterval, Low: int(lo), High: int(hi)}
}

// inc adds one with saturation, so a bound at MaxInt never wraps negative.
func inc(v int64) int64 {
	if v == math.MaxInt64 {
		return v
	}
	return v + 1
}

// Add normalises the row and stores it.
func (s *Sketch) Add(row Row) {
	n := s.Normalize(row)
	switch n.Kind {
	case KindNull:
		s.null++
	case KindEmpty:
		s.empty++
	case KindInterval:
		s.bump(n.Low, n.High)
	}
}

// AddNull records one unknown (NULL) row.
func (s *Sketch) AddNull() { s.null++ }

// AddEmpty records one known empty range.
func (s *Sketch) AddEmpty() { s.empty++ }

// AddInterval records one already-normalised half-open interval [lo, hi).
// lo must be >= 0, hi <= Domain and lo < hi.
func (s *Sketch) AddInterval(lo, hi int) error {
	if lo < 0 || hi > s.domain || lo >= hi {
		return ErrOutOfDomain
	}
	s.bump(lo, hi)
	return nil
}

func (s *Sketch) bump(lo, hi int) {
	s.cells[lo*s.width+hi]++
	s.total++
	s.prefix = nil
}

// Counts returns the row counts by kind.
func (s *Sketch) Counts() Counts {
	return Counts{Null: s.null, Empty: s.empty, Intervals: s.total}
}

// PairCount returns the exact number of rows normalised to [lo, hi).
func (s *Sketch) PairCount(lo, hi int) (int64, error) {
	if lo < 0 || hi > s.domain || lo >= hi {
		return 0, ErrOutOfDomain
	}
	return s.cells[lo*s.width+hi], nil
}

// Merge adds every count of other into s. Both sketches must share a domain.
func (s *Sketch) Merge(other *Sketch) error {
	if other == nil {
		return ErrNilSketch
	}
	if other.domain != s.domain {
		return ErrDomainMismatch
	}
	for i, v := range other.cells {
		s.cells[i] += v
	}
	s.null += other.null
	s.empty += other.empty
	s.total += other.total
	s.prefix = nil
	return nil
}

// Retract subtracts every count of other from s, undoing a previous Merge of
// that shard. If any counter would become negative, ErrUnderflow is returned
// and s is left unchanged (the check is performed before any mutation).
// other must share s's domain; its own counts must be internally valid.
func (s *Sketch) Retract(other *Sketch) error {
	if other == nil {
		return ErrNilSketch
	}
	if other.domain != s.domain {
		return ErrDomainMismatch
	}
	if other.total < 0 || other.null < 0 || other.empty < 0 {
		return ErrUnderflow
	}
	if s.total < other.total || s.null < other.null || s.empty < other.empty {
		return ErrUnderflow
	}
	for i, v := range other.cells {
		if v != 0 && s.cells[i] < v {
			return ErrUnderflow
		}
	}
	for i, v := range other.cells {
		s.cells[i] -= v
	}
	s.null -= other.null
	s.empty -= other.empty
	s.total -= other.total
	s.prefix = nil
	return nil
}

// Query answers the three relations for a raw query range. The range is
// normalised like an input row; NULL and empty queries are rejected.
func (s *Sketch) Query(row Row) (QueryResult, error) {
	n := s.Normalize(row)
	switch n.Kind {
	case KindNull:
		return QueryResult{}, ErrNullQuery
	case KindEmpty:
		return QueryResult{}, ErrEmptyQuery
	}
	return s.QueryInterval(n.Low, n.High)
}

// QueryInterval answers the three relations for the already-normalised
// half-open query range [lo, hi). It must be non-empty and inside the domain.
func (s *Sketch) QueryInterval(lo, hi int) (QueryResult, error) {
	if lo < 0 || hi > s.domain || lo >= hi {
		return QueryResult{}, ErrOutOfDomain
	}
	s.ensurePrefix()
	p := s.prefix
	last := s.domain + 1
	width := s.domain + 2

	// Intersects: lo' < qhi and hi' > qlo.
	knownIntersects := p[hi*width+last] - p[hi*width+(lo+1)]
	// Containing: lo' <= qlo and hi' >= qhi.
	knownContaining := p[(lo+1)*width+last] - p[(lo+1)*width+hi]
	// Contained: lo' >= qlo and hi' <= qhi.
	knownContained := p[last*width+(hi+1)] - p[lo*width+(hi+1)]

	r := RelationCount{Known: knownIntersects, Unknown: s.null}
	c := RelationCount{Known: knownContaining, Unknown: s.null}
	d := RelationCount{Known: knownContained, Unknown: s.null}
	return QueryResult{Intersects: r, Containing: c, Contained: d}, nil
}

func (s *Sketch) ensurePrefix() {
	if s.prefix != nil {
		return
	}
	pw := s.domain + 2
	pref := make([]int64, pw*pw)
	for i := 1; i < pw; i++ {
		row := i * pw
		prevRow := (i - 1) * pw
		cellRow := (i - 1) * s.width
		for j := 1; j < pw; j++ {
			v := s.cells[cellRow+(j-1)]
			pref[row+j] = v + pref[prevRow+j] + pref[row+j-1] - pref[prevRow+j-1]
		}
	}
	s.prefix = pref
}
