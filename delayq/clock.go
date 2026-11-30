// Package delayq implements a multi-tenant delayed queue whose dispatch time
// is computed against tenant-specific business calendars.
//
// All time handling is deliberately self contained: local wall-clock values
// (LocalClock) are resolved to absolute UTC instants through a synthetic Zone
// so tests do not depend on the host tzdata and remain fully deterministic.
package delayq

import (
	"fmt"
	"time"
)

// Clock abstracts "now" so concurrency tests can run against a controlled
// virtual clock while production code uses SystemClock.
type Clock interface {
	Now() time.Time
}

// SystemClock reports the real wall-clock time, always in UTC.
type SystemClock struct{}

// Now returns the current UTC time.
func (SystemClock) Now() time.Time { return time.Now().UTC() }

// VirtualClock is a manually advanced clock used by deterministic tests.
type VirtualClock struct {
	t time.Time
}

// NewVirtualClock creates a virtual clock anchored at the given instant.
func NewVirtualClock(start time.Time) *VirtualClock {
	return &VirtualClock{t: start.UTC()}
}

// Now returns the current virtual time in UTC.
func (c *VirtualClock) Now() time.Time { return c.t.UTC() }

// Advance moves the virtual clock forward by d (negative values are ignored).
func (c *VirtualClock) Advance(d time.Duration) {
	if d > 0 {
		c.t = c.t.Add(d)
	}
}

// Date is a calendar date in the zone's own calendar (no timezone attached).
type Date struct {
	Year  int
	Month time.Month
	Day   int
}

// NewDate constructs a Date from its calendar components.
func NewDate(y int, m time.Month, d int) Date { return Date{Year: y, Month: m, Day: d} }

// DateFromTime extracts the calendar date of t, ignoring its location.
func DateFromTime(t time.Time) Date {
	return Date{Year: t.Year(), Month: t.Month(), Day: t.Day()}
}

// MidnightUTC returns the date as an UTC midnight instant, useful for
// constructing synthetic transition instants.
func (d Date) MidnightUTC() time.Time {
	return time.Date(d.Year, d.Month, d.Day, 0, 0, 0, 0, time.UTC)
}

// AddDays returns the date n calendar days later.
func (d Date) AddDays(n int) Date {
	return DateFromTime(d.MidnightUTC().AddDate(0, 0, n))
}

// Weekday returns the day of week of the calendar date.
func (d Date) Weekday() time.Weekday { return d.MidnightUTC().Weekday() }

// String renders the date as YYYY-MM-DD.
func (d Date) String() string {
	return fmt.Sprintf("%04d-%02d-%02d", d.Year, int(d.Month), d.Day)
}

// LocalClock is a wall-clock reading without offset: it only makes sense when
// resolved against a Zone. Fold selects which occurrence is meant when a local
// time repeats (DST fallback): Fold=0 means the first occurrence (still on
// summer offset), Fold=1 means the second occurrence (already on winter
// offset). It mirrors the convention used by time.Time.Sleep/Zone APIs.
type LocalClock struct {
	Date
	Hour, Min, Sec, Nsec int
	Fold                 uint8
}

// NewLocalClock builds a local wall-clock value (fold defaults to 0).
func NewLocalClock(d Date, hour, min, sec, nsec int) LocalClock {
	return LocalClock{Date: d, Hour: hour, Min: min, Sec: sec, Nsec: nsec}
}

// WithFold returns a copy with the DST occurrence selector set.
func (l LocalClock) WithFold(fold uint8) LocalClock {
	l.Fold = fold
	return l
}

// String renders the local clock as YYYY-MM-DD HH:MM:SS with fold marker.
func (l LocalClock) String() string {
	return fmt.Sprintf("%s %02d:%02d:%02d fold=%d",
		l.Date.String(), l.Hour, l.Min, l.Sec, l.Fold)
}

// dayOrdinal counts calendar days from the proleptic Gregorian epoch; it is
// a zone-free coordinate so that local wall-clock readings can be compared
// without mixing in absolute instants.
func (d Date) dayOrdinal() int64 {
	return d.MidnightUTC().Unix() / 86400
}

// pseudoInstant converts the wall-clock fields to a comparable numeric value
// used only for ordering local readings; it is NOT an absolute timestamp.
// The unit is nanoseconds since the proleptic Gregorian epoch measured in
// "local time" (day ordinal plus time-of-day), independent of any offset.
func (l LocalClock) pseudoInstant() int64 {
	return l.Date.dayOrdinal()*int64(24*time.Hour) +
		int64(l.Hour)*int64(time.Hour) +
		int64(l.Min)*int64(time.Minute) +
		int64(l.Sec)*int64(time.Second) +
		int64(l.Nsec)
}

// localFromInstant applies offset to an UTC instant and decomposes the result
// into calendar components (calendar math in UTC, which is arithmetic-safe).
func localFromInstant(t time.Time, offset time.Duration) LocalClock {
	l := t.Add(offset)
	return LocalClock{
		Date: NewDate(l.Year(), l.Month(), l.Day()),
		Hour: l.Hour(), Min: l.Minute(), Sec: l.Second(), Nsec: l.Nanosecond(),
	}
}
