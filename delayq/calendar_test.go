package delayq

import (
	"errors"
	"testing"
	"time"
)

const testTenant TenantID = "tenant-a"

func newTestCalendar(t *testing.T, version int, window Window, holidays ...Date) *Calendar {
	t.Helper()
	cal, err := NewCalendar(testTenant, version, testZone(), window, holidays...)
	if err != nil {
		t.Fatalf("NewCalendar: %v", err)
	}
	return cal
}

func TestSchedule_WithinWindowKeepsInstant(t *testing.T) {
	// Mon 2026-06-15, window 09:00-18:00 local.
	cal := newTestCalendar(t, 1, NewWindow(9, 0, 0, 18, 0, 0))
	r, err := cal.Schedule(NewLocalClock(NewDate(2026, time.June, 15), 10, 30, 0, 0), time.Hour)
	if err != nil {
		t.Fatalf("Schedule: %v", err)
	}
	// 10:30 local (+5h) -> 05:30 UTC.
	want := time.Date(2026, time.June, 15, 5, 30, 0, 0, time.UTC)
	if !r.Instant.Equal(want) {
		t.Fatalf("instant = %s, want %s", r.Instant, want)
	}
	if r.BusinessDate != NewDate(2026, time.June, 15) {
		t.Fatalf("business date = %s", r.BusinessDate)
	}
}

func TestSchedule_BeforeWindowMovesToStart(t *testing.T) {
	cal := newTestCalendar(t, 1, NewWindow(9, 0, 0, 18, 0, 0))
	r, err := cal.Schedule(NewLocalClock(NewDate(2026, time.June, 15), 7, 0, 0, 0), 24*time.Hour)
	if err != nil {
		t.Fatalf("Schedule: %v", err)
	}
	// Window start 09:00 local (+5h) -> 04:00 UTC.
	want := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	if !r.Instant.Equal(want) {
		t.Fatalf("instant = %s, want %s", r.Instant, want)
	}
}

func TestSchedule_AtWindowEndIsExclusiveAndRollsToNextDay(t *testing.T) {
	cal := newTestCalendar(t, 1, NewWindow(9, 0, 0, 18, 0, 0))
	// 18:00 local is exclusive -> next business day window start.
	r, err := cal.Schedule(NewLocalClock(NewDate(2026, time.June, 15), 18, 0, 0, 0), 24*time.Hour)
	if err != nil {
		t.Fatalf("Schedule: %v", err)
	}
	if r.BusinessDate != NewDate(2026, time.June, 16) {
		t.Fatalf("business date = %s, want 2026-06-16", r.BusinessDate)
	}
	want := time.Date(2026, time.June, 16, 4, 0, 0, 0, time.UTC)
	if !r.Instant.Equal(want) {
		t.Fatalf("instant = %s, want %s", r.Instant, want)
	}
}

func TestSchedule_WeekendSkipsToMonday(t *testing.T) {
	cal := newTestCalendar(t, 1, NewWindow(9, 0, 0, 18, 0, 0))
	// Sat 2026-06-13 10:00 -> Mon 2026-06-15 09:00 local.
	r, err := cal.Schedule(NewLocalClock(NewDate(2026, time.June, 13), 10, 0, 0, 0), 72*time.Hour)
	if err != nil {
		t.Fatalf("Schedule: %v", err)
	}
	if r.BusinessDate != NewDate(2026, time.June, 15) {
		t.Fatalf("business date = %s, want Monday 2026-06-15", r.BusinessDate)
	}
	want := time.Date(2026, time.June, 15, 4, 0, 0, 0, time.UTC)
	if !r.Instant.Equal(want) {
		t.Fatalf("instant = %s, want %s", r.Instant, want)
	}
}

func TestSchedule_HolidaySkips(t *testing.T) {
	holiday := NewDate(2026, time.June, 16) // Tuesday holiday
	cal := newTestCalendar(t, 1, NewWindow(9, 0, 0, 18, 0, 0), holiday)
	// Mon 15th 20:00 (after window) -> Wed 17th window start.
	r, err := cal.Schedule(NewLocalClock(NewDate(2026, time.June, 15), 20, 0, 0, 0), 72*time.Hour)
	if err != nil {
		t.Fatalf("Schedule: %v", err)
	}
	if r.BusinessDate != NewDate(2026, time.June, 17) {
		t.Fatalf("business date = %s, want 2026-06-17", r.BusinessDate)
	}
}

func TestSchedule_HolidayCancellationPicksUpHoliday(t *testing.T) {
	holiday := NewDate(2026, time.June, 16)
	v1 := newTestCalendar(t, 1, NewWindow(9, 0, 0, 18, 0, 0))
	v2 := newTestCalendar(t, 2, NewWindow(9, 0, 0, 18, 0, 0), holiday)

	original := NewLocalClock(NewDate(2026, time.June, 15), 20, 0, 0, 0)
	r1, err := v1.Schedule(original, 72*time.Hour)
	if err != nil {
		t.Fatalf("v1 Schedule: %v", err)
	}
	if r1.BusinessDate != NewDate(2026, time.June, 16) {
		t.Fatalf("v1 business date = %s, want 06-16", r1.BusinessDate)
	}
	r2, err := v2.Schedule(original, 72*time.Hour)
	if err != nil {
		t.Fatalf("v2 Schedule: %v", err)
	}
	if r2.BusinessDate != NewDate(2026, time.June, 17) {
		t.Fatalf("v2 business date = %s, want 06-17 after holiday inserted", r2.BusinessDate)
	}
	if r2.CalendarVer != 2 {
		t.Fatalf("v2 result version = %d", r2.CalendarVer)
	}
}

func TestSchedule_OvernightWindow(t *testing.T) {
	// Window 22:00 local to 02:00 local next day.
	cal := newTestCalendar(t, 1, NewWindow(22, 0, 0, 2, 0, 0))
	// Mon 2026-06-15 23:30 local is inside the overnight window.
	r, err := cal.Schedule(NewLocalClock(NewDate(2026, time.June, 15), 23, 30, 0, 0), 6*time.Hour)
	if err != nil {
		t.Fatalf("Schedule: %v", err)
	}
	if r.BusinessDate != NewDate(2026, time.June, 15) {
		t.Fatalf("business date = %s, want 06-15 (window owner)", r.BusinessDate)
	}
	// 23:30 local +5h -> 18:30 UTC.
	want := time.Date(2026, time.June, 15, 18, 30, 0, 0, time.UTC)
	if !r.Instant.Equal(want) {
		t.Fatalf("instant = %s, want %s", r.Instant, want)
	}

	// 03:00 local is after the window that opened Sunday night (ended 02:00);
	// it therefore waits for the window owned by Monday 22:00 local.
	r2, err := cal.Schedule(NewLocalClock(NewDate(2026, time.June, 15), 3, 0, 0, 0), 24*time.Hour)
	if err != nil {
		t.Fatalf("Schedule overnight roll: %v", err)
	}
	if r2.BusinessDate != NewDate(2026, time.June, 15) {
		t.Fatalf("business date = %s, want 06-15 (owner of the next overnight window)", r2.BusinessDate)
	}
	// Window opens Mon 22:00 local (+5h) -> 17:00 UTC.
	want2 := time.Date(2026, time.June, 15, 17, 0, 0, 0, time.UTC)
	if !r2.Instant.Equal(want2) {
		t.Fatalf("rolled instant = %s, want %s", r2.Instant, want2)
	}
}

func TestSchedule_MaxLateExpiry(t *testing.T) {
	cal := newTestCalendar(t, 1, NewWindow(9, 0, 0, 18, 0, 0))
	// Saturday request; only 1h of acceptable lateness cannot reach Monday.
	_, err := cal.Schedule(NewLocalClock(NewDate(2026, time.June, 13), 12, 0, 0, 0), time.Hour)
	if !errors.Is(err, ErrExpired) {
		t.Fatalf("err = %v, want ErrExpired", err)
	}
}

func TestSchedule_DSTGapCarriesAdjustmentFlag(t *testing.T) {
	// All-day window 00:00-23:59 so the gap itself is the thing under test.
	cal := newTestCalendar(t, 1, NewWindow(0, 0, 0, 23, 59, 59))
	// Local 02:30 on spring-forward Monday does not exist and is adjusted to
	// 03:00 local (22:00 UTC Sunday); allow a bound large enough to absorb the jump.
	r, err := cal.Schedule(NewLocalClock(NewDate(2026, time.March, 9), 2, 30, 0, 0), 6*time.Hour)
	if err != nil {
		t.Fatalf("Schedule: %v", err)
	}
	if !r.GapAdjusted {
		t.Fatal("expected GapAdjusted flag on DST gap")
	}
	want := time.Date(2026, time.March, 8, 22, 0, 0, 0, time.UTC)
	if !r.Instant.Equal(want) {
		t.Fatalf("instant = %s, want adjusted %s", r.Instant, want)
	}
}

func TestSchedule_RepeatedHourBothFoldsSchedule(t *testing.T) {
	cal := newTestCalendar(t, 1, NewWindow(0, 0, 0, 23, 59, 59))
	loc := NewLocalClock(NewDate(2026, time.November, 2), 1, 30, 0, 0)
	r1, err := cal.Schedule(loc.WithFold(0), 2*time.Hour)
	if err != nil {
		t.Fatalf("fold=0 Schedule: %v", err)
	}
	r2, err := cal.Schedule(loc.WithFold(1), 2*time.Hour)
	if err != nil {
		t.Fatalf("fold=1 Schedule: %v", err)
	}
	if !r1.Instant.Before(r2.Instant) {
		t.Fatalf("fold=0 (%s) must schedule before fold=1 (%s)", r1.Instant, r2.Instant)
	}
	if r2.Instant.Sub(r1.Instant) != time.Hour {
		t.Fatalf("fold separation = %s, want 1h", r2.Instant.Sub(r1.Instant))
	}
}

func TestNewCalendar_RejectsBadInputs(t *testing.T) {
	if _, err := NewCalendar("t", 1, nil, NewWindow(9, 0, 0, 18, 0, 0)); err == nil {
		t.Fatal("expected error for nil zone")
	}
	if _, err := NewCalendar("t", 0, testZone(), NewWindow(9, 0, 0, 18, 0, 0)); err == nil {
		t.Fatal("expected error for non-positive version")
	}
}
