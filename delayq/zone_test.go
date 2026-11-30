package delayq

import (
	"testing"
	"time"
)

// testZone builds the synthetic zone used by the whole test suite.
//
// Spring: at 2026-03-08 22:00 UTC the offset jumps +4h -> +5h, so local
// clocks leap 02:00 -> 03:00 on Monday Mar 9 (the local hour 02:00-03:00
// never happens). Fall: at 2026-11-01 21:00 UTC the offset drops +5h -> +4h,
// so local clocks leap 02:00 -> 01:00 on Monday Nov 2 (the local hour
// 01:00-02:00 is lived through twice). It mirrors a northern-hemisphere DST
// pattern without depending on host tzdata, and both transition local dates
// are weekdays so calendar tests exercise the gap/repeated hours directly.
func testZone() *Zone {
	return NewZone("Test/Synthetic", 4*time.Hour,
		Transition{
			At:           time.Date(2026, 3, 8, 22, 0, 0, 0, time.UTC),
			OffsetBefore: 4 * time.Hour,
			OffsetAfter:  5 * time.Hour,
		},
		Transition{
			At:           time.Date(2026, 11, 1, 21, 0, 0, 0, time.UTC),
			OffsetBefore: 5 * time.Hour,
			OffsetAfter:  4 * time.Hour,
		},
	)
}

func TestZoneInstant_NormalUniqueTime(t *testing.T) {
	z := testZone()
	// 2026-06-15 12:00 local, summer offset +5h -> 07:00 UTC.
	r := z.Instant(NewLocalClock(NewDate(2026, time.June, 15), 12, 0, 0, 0))
	if r.Kind != ResolveNormal {
		t.Fatalf("expected normal resolve, got %v", r)
	}
	want := time.Date(2026, time.June, 15, 7, 0, 0, 0, time.UTC)
	if !r.Instant.Equal(want) {
		t.Fatalf("instant = %s, want %s", r.Instant, want)
	}
	if r.ChosenOff != 5*time.Hour {
		t.Fatalf("offset = %s, want 5h", r.ChosenOff)
	}
}

func TestZoneInstant_DSTGapIsAdjustedForward(t *testing.T) {
	z := testZone()
	// Local 02:30 on Monday 2026-03-09 never exists: 02:00 local jumps to 03:00.
	r := z.Instant(NewLocalClock(NewDate(2026, time.March, 9), 2, 30, 0, 0))
	if r.Kind != ResolveGap || !r.GapAdjusted {
		t.Fatalf("expected gap adjustment, got %v", r)
	}
	// First valid instant is the transition itself: 22:00 UTC = 03:00 local.
	want := time.Date(2026, time.March, 8, 22, 0, 0, 0, time.UTC)
	if !r.Instant.Equal(want) {
		t.Fatalf("gap instant = %s, want %s", r.Instant, want)
	}
	if r.ChosenOff != 5*time.Hour {
		t.Fatalf("gap offset = %s, want 5h", r.ChosenOff)
	}
}

func TestZoneInstant_DSTRepeatedHourFoldSelectsOccurrence(t *testing.T) {
	z := testZone()
	loc := NewLocalClock(NewDate(2026, time.November, 2), 1, 30, 0, 0)

	first := z.Instant(loc.WithFold(0))
	if first.Kind != ResolveRepeated {
		t.Fatalf("fold=0: expected repeated resolve, got %v", first)
	}
	// First occurrence still on summer offset +5h: 01:30 local -> 20:30 UTC (Nov 1).
	wantFirst := time.Date(2026, time.November, 1, 20, 30, 0, 0, time.UTC)
	if !first.Instant.Equal(wantFirst) {
		t.Fatalf("fold=0 instant = %s, want %s", first.Instant, wantFirst)
	}
	if first.ChosenOff != 5*time.Hour {
		t.Fatalf("fold=0 offset = %s, want 5h", first.ChosenOff)
	}

	second := z.Instant(loc.WithFold(1))
	if second.Kind != ResolveRepeated {
		t.Fatalf("fold=1: expected repeated resolve, got %v", second)
	}
	// Second occurrence on winter offset +4h: 01:30 local -> 21:30 UTC (Nov 1).
	wantSecond := time.Date(2026, time.November, 1, 21, 30, 0, 0, time.UTC)
	if !second.Instant.Equal(wantSecond) {
		t.Fatalf("fold=1 instant = %s, want %s", second.Instant, wantSecond)
	}
	if second.ChosenOff != 4*time.Hour {
		t.Fatalf("fold=1 offset = %s, want 4h", second.ChosenOff)
	}
	if !first.Instant.Before(second.Instant) {
		t.Fatal("fold=0 occurrence must be earlier than fold=1 occurrence")
	}
}

func TestZoneLocalRoundTrip(t *testing.T) {
	z := testZone()
	cases := []struct {
		utc time.Time
		out LocalClock
	}{
		{time.Date(2026, time.January, 10, 0, 0, 0, 0, time.UTC),
			NewLocalClock(NewDate(2026, time.January, 10), 4, 0, 0, 0)},
		{time.Date(2026, time.July, 10, 0, 0, 0, 0, time.UTC),
			NewLocalClock(NewDate(2026, time.July, 10), 5, 0, 0, 0)},
		// The repeated hour, second occurrence (21:00 UTC Nov 1 is post-transition).
		{time.Date(2026, time.November, 1, 21, 0, 0, 0, time.UTC),
			NewLocalClock(NewDate(2026, time.November, 2), 1, 0, 0, 0)},
	}
	for _, c := range cases {
		got := z.Local(c.utc)
		if got.Date != c.out.Date || got.Hour != c.out.Hour || got.Min != c.out.Min || got.Sec != c.out.Sec {
			t.Errorf("Local(%s) = %s, want %s", c.utc, got, c.out)
		}
	}
}

func TestZoneOffsetAtTransitionBoundaries(t *testing.T) {
	z := testZone()
	// Instant strictly before the spring transition keeps the old offset.
	before := time.Date(2026, time.March, 8, 21, 59, 59, 0, time.UTC)
	if off := z.OffsetAt(before); off != 4*time.Hour {
		t.Fatalf("offset before transition = %s, want 4h", off)
	}
	at := time.Date(2026, time.March, 8, 22, 0, 0, 0, time.UTC)
	if off := z.OffsetAt(at); off != 5*time.Hour {
		t.Fatalf("offset at transition = %s, want 5h", off)
	}
}
