package mdinterval

import (
	"testing"
	"time"
)

// testOrdinal is an independent proleptic-Gregorian day count with epoch
// 0001-01-01. It is derived directly from the leap-year rules rather than from
// the Hinnant algorithm used in the package, so it can catch algorithmic bugs.
func testOrdinal(d Date) int64 {
	y := d.Year
	days := int64(365*(y-1) + (y-1)/4 - (y-1)/100 + (y-1)/400)
	monthDays := [...]int{31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31}
	for m := 1; m < d.Month; m++ {
		days += int64(monthDays[m-1])
		if m == 2 && IsLeapYear(y) {
			days++
		}
	}
	return days + int64(d.Day-1)
}

// TestOrdinalAgainstIndependentFormula checks the package's day numbering
// against the independent closed-form count, including century leap rules.
func TestOrdinalAgainstIndependentFormula(t *testing.T) {
	dates := []Date{
		{1, 1, 1}, {1, 12, 31}, {4, 2, 29}, {100, 3, 1}, {400, 2, 29},
		{1582, 10, 15}, {1900, 2, 28}, {1900, 3, 1}, {2000, 2, 29},
		{2023, 1, 1}, {2024, 2, 29}, {2024, 12, 31}, {9999, 12, 31},
	}
	const offset = int64(719162) // 0001-01-01 has package ordinal -719162
	for _, d := range dates {
		got := d.ordinal()
		if want := testOrdinal(d) - offset; got != want {
			t.Fatalf("%s ordinal = %d, independent formula = %d", d, got, want)
		}
	}
}

// TestOrdinalSequenceContiguous walks long spans and checks that consecutive
// day numbers map back to consecutive legal dates.
func TestOrdinalSequenceContiguous(t *testing.T) {
	for _, span := range []struct{ start, end string }{
		{"2023-12-01", "2024-03-01"},
		{"1999-12-01", "2000-03-01"},
		{"1899-12-01", "1901-03-01"},
		{"0001-01-01", "0001-03-01"},
		{"9999-10-01", "9999-12-31"},
	} {
		s, e := MustParseDate(span.start), MustParseDate(span.end)
		prev := s
		for ord := s.ordinal() + 1; ord <= e.ordinal(); ord++ {
			d := dateFromOrdinal(ord)
			if d.ordinal() != ord {
				t.Fatalf("ordinal %d maps to %s (ordinal %d)", ord, d, d.ordinal())
			}
			if d.Compare(prev) != 1 {
				t.Fatalf("%s does not follow %s", d, prev)
			}
			if err := d.Validate(); err != nil {
				t.Fatalf("%s produced by ordinal %d is invalid: %v", d, ord, err)
			}
			prev = d
		}
	}
}

// TestStdlibCrossCheck compares against Go's time package inside the range
// where time.Duration does not saturate.
func TestStdlibCrossCheck(t *testing.T) {
	anchor := time.Date(1970, 1, 1, 0, 0, 0, 0, time.UTC)
	for _, s := range MustParseDateList(
		"1890-01-01", "1900-02-28", "1900-03-01", "1970-01-01",
		"2000-02-29", "2024-02-29", "2024-12-31", "2050-12-31",
	) {
		want := time.Date(s.Year, time.Month(s.Month), s.Day, 0, 0, 0, 0, time.UTC)
		days := int64(want.Sub(anchor).Hours() / 24)
		if got := s.ordinal(); got != days {
			t.Fatalf("%s ordinal = %d, stdlib says %d", s, got, days)
		}
	}
}
