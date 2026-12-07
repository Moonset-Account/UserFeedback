package mdinterval

import (
	"fmt"
)

// MinYear and MaxYear bound the Gregorian start dates accepted by this package.
// Interval arithmetic itself is not bounded by these values: only dates supplied
// by callers (and therefore query start-date ranges) are validated.
const (
	MinYear = 1
	MaxYear = 9999
)

// Date is a proleptic Gregorian calendar date. It is also used for the
// (possibly out-of-input-range) result of applying an Interval.
type Date struct {
	Year  int
	Month int // 1..12
	Day   int // 1..daysInMonth
}

// NewDate validates and constructs a date.
func NewDate(year, month, day int) (Date, error) {
	d := Date{Year: year, Month: month, Day: day}
	if err := d.Validate(); err != nil {
		return Date{}, err
	}
	return d, nil
}

// Validate reports whether d is a legal Gregorian date in [MinYear, MaxYear].
func (d Date) Validate() error {
	if d.Year < MinYear || d.Year > MaxYear {
		return fmt.Errorf("mdinterval: year %d outside supported range [%d,%d]", d.Year, MinYear, MaxYear)
	}
	if d.Month < 1 || d.Month > 12 {
		return fmt.Errorf("mdinterval: month %d outside [1,12]", d.Month)
	}
	dim := DaysInMonth(d.Year, d.Month)
	if d.Day < 1 || d.Day > dim {
		return fmt.Errorf("mdinterval: day %d outside [1,%d] for %04d-%02d", d.Day, dim, d.Year, d.Month)
	}
	return nil
}

// ParseDate parses exactly "YYYY-MM-DD" (four year digits).
func ParseDate(s string) (Date, error) {
	if len(s) != 10 || s[4] != '-' || s[7] != '-' {
		return Date{}, fmt.Errorf("mdinterval: invalid date %q, want YYYY-MM-DD", s)
	}
	digits := s[0:4] + s[5:7] + s[8:10]
	for i := 0; i < len(digits); i++ {
		if digits[i] < '0' || digits[i] > '9' {
			return Date{}, fmt.Errorf("mdinterval: invalid date %q, want YYYY-MM-DD", s)
		}
	}
	atoi := func(b string) int {
		n := 0
		for i := 0; i < len(b); i++ {
			n = n*10 + int(b[i]-'0')
		}
		return n
	}
	d := Date{Year: atoi(s[0:4]), Month: atoi(s[5:7]), Day: atoi(s[8:10])}
	if err := d.Validate(); err != nil {
		return Date{}, err
	}
	return d, nil
}

// MustParseDate is ParseDate with a panic on invalid input. It is intended for
// tests, examples and static scripts.
func MustParseDate(s string) Date {
	d, err := ParseDate(s)
	if err != nil {
		panic(err)
	}
	return d
}

// String renders a Date as YYYY-MM-DD. Years above 9999 (which can only come
// from interval arithmetic) render with more than four digits.
func (d Date) String() string {
	return fmt.Sprintf("%04d-%02d-%02d", d.Year, d.Month, d.Day)
}

// IsLeapYear reports whether year is a Gregorian leap year.
func IsLeapYear(year int) bool {
	return (year%4 == 0 && year%100 != 0) || year%400 == 0
}

// DaysInMonth returns the number of days in month of year. It returns 0 for an
// invalid month number.
func DaysInMonth(year, month int) int {
	switch month {
	case 1, 3, 5, 7, 8, 10, 12:
		return 31
	case 4, 6, 9, 11:
		return 30
	case 2:
		if IsLeapYear(year) {
			return 29
		}
		return 28
	default:
		return 0
	}
}

// floorDiv returns floor(a/b) for a positive divisor b.
func floorDiv(a, b int64) int64 {
	q := a / b
	if a%b < 0 {
		q--
	}
	return q
}

// daysFromCivil converts a proleptic Gregorian date to a day number, using
// Howard Hinnant's civil-from-days algorithms. The epoch is irrelevant as long
// as the same conversion is used everywhere; 1970-01-01 maps to 0.
func daysFromCivil(y, m, d int) int64 {
	if m <= 2 {
		y--
	}
	era := floorDiv(int64(y), 400)
	yoe := y - int(era)*400 // [0,399]
	mp := m - 3
	if m <= 2 {
		mp = m + 9
	}
	doy := (153*mp+2)/5 + d - 1
	doe := yoe*365 + yoe/4 - yoe/100 + doy
	return era*146097 + int64(doe) - 719468
}

// civilFromDays converts a day number back to a proleptic Gregorian date.
func civilFromDays(z int64) (int, int, int) {
	z += 719468
	era := floorDiv(z, 146097)
	doe := z - era*146097 // [0,146096]
	yoe := (doe - doe/1460 + doe/36524 - doe/146096) / 365
	y := int(yoe) + int(era)*400
	doy := doe - (365*yoe + yoe/4 - yoe/100)
	mp := (5*doy + 2) / 153
	d := int(doy-(153*mp+2)/5) + 1
	m := int(mp) + 3
	if mp >= 10 {
		m = int(mp) - 9
		y++
	}
	return y, m, d
}

func (d Date) ordinal() int64 {
	return daysFromCivil(d.Year, d.Month, d.Day)
}

func dateFromOrdinal(z int64) Date {
	y, m, d := civilFromDays(z)
	return Date{Year: y, Month: m, Day: d}
}

// Compare orders two dates by their day number.
func (d Date) Compare(other Date) int {
	a, b := d.ordinal(), other.ordinal()
	switch {
	case a < b:
		return -1
	case a > b:
		return 1
	default:
		return 0
	}
}

// AddMonthsClamped moves d by whole calendar months. If the target month has
// fewer days than d's day-of-month, the day is clamped to the target month end.
// Negative month counts are supported.
func (d Date) AddMonthsClamped(months int) Date {
	total := int64(d.Year)*12 + int64(d.Month-1) + int64(months)
	q := floorDiv(total, 12)
	y := int(q)
	m := int(total-q*12) + 1
	day := d.Day
	if dim := DaysInMonth(y, m); day > dim {
		day = dim
	}
	return Date{Year: y, Month: m, Day: day}
}

// AddDays moves d by whole days using the day-number representation.
func (d Date) AddDays(days int) Date {
	return dateFromOrdinal(d.ordinal() + int64(days))
}

// DateRange is a non-empty inclusive range of legal start dates.
type DateRange struct {
	Start Date
	End   Date
}

// NewDateRange validates the endpoints and their order.
func NewDateRange(start, end Date) (DateRange, error) {
	r := DateRange{Start: start, End: end}
	if err := r.Validate(); err != nil {
		return DateRange{}, err
	}
	return r, nil
}

// Validate checks that both endpoints are legal and Start <= End.
func (r DateRange) Validate() error {
	if err := r.Start.Validate(); err != nil {
		return fmt.Errorf("mdinterval: invalid range start: %w", err)
	}
	if err := r.End.Validate(); err != nil {
		return fmt.Errorf("mdinterval: invalid range end: %w", err)
	}
	if r.Start.Compare(r.End) > 0 {
		return fmt.Errorf("mdinterval: range start %s is after end %s", r.Start, r.End)
	}
	return nil
}

// Contains reports whether d lies inside r. Both values are expected to be
// valid dates.
func (r DateRange) Contains(d Date) bool {
	return d.Compare(r.Start) >= 0 && d.Compare(r.End) <= 0
}

// Days returns the inclusive number of start dates in r.
func (r DateRange) Days() int64 {
	return r.End.ordinal() - r.Start.ordinal() + 1
}

// String renders the inclusive range.
func (r DateRange) String() string {
	return r.Start.String() + ".." + r.End.String()
}

// MustParseDateList is a small helper used by examples and tests.
func MustParseDateList(values ...string) []Date {
	out := make([]Date, 0, len(values))
	for _, v := range values {
		out = append(out, MustParseDate(v))
	}
	return out
}
