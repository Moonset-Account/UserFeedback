package delayq

import (
	"errors"
	"time"
)

// Window is the daily on-call (dispatch) window expressed as local
// wall-clock hour:minute:second. Start is inclusive, End is exclusive.
// End may be smaller than Start to denote an overnight window spanning into
// the next calendar day; End==0 means midnight at the end of the day.
type Window struct {
	StartH, StartM, StartS int
	EndH, EndM, EndS       int
}

// NewWindow constructs a daily on-call window.
func NewWindow(sh, sm, ss, eh, em, es int) Window {
	return Window{StartH: sh, StartM: sm, StartS: ss, EndH: eh, EndM: em, EndS: es}
}

// startOf returns the local reading of the window start on date d.
func (w Window) startOf(d Date) LocalClock {
	return NewLocalClock(d, w.StartH, w.StartM, w.StartS, 0)
}

// endOf returns the local reading of the window end. An end earlier than (or
// equal to) the start belongs to the following calendar day.
func (w Window) endOf(d Date) LocalClock {
	endDate := d
	if w.endsBeforeOrAtStart() {
		endDate = d.AddDays(1)
	}
	return NewLocalClock(endDate, w.EndH, w.EndM, w.EndS, 0)
}

func (w Window) endsBeforeOrAtStart() bool {
	start := w.StartH*3600 + w.StartM*60 + w.StartS
	end := w.EndH*3600 + w.EndM*60 + w.EndS
	return end <= start
}

// Holiday is a date on which no regular dispatch window opens.
type Holiday = Date

// Calendar is an immutable versioned business calendar for one tenant.
type Calendar struct {
	Tenant   TenantID
	Version  int
	Zone     *Zone
	Window   Window
	Holidays map[string]struct{}
}

// NewCalendar constructs a calendar. Holidays may be passed in any order.
func NewCalendar(tenant TenantID, version int, zone *Zone, window Window, holidays ...Date) (*Calendar, error) {
	if zone == nil {
		return nil, errors.New("delayq: calendar requires a zone")
	}
	if version < 1 {
		return nil, errors.New("delayq: calendar version must be >= 1")
	}
	hs := make(map[string]struct{}, len(holidays))
	for _, h := range holidays {
		hs[h.String()] = struct{}{}
	}
	return &Calendar{
		Tenant:   tenant,
		Version:  version,
		Zone:     zone,
		Window:   window,
		Holidays: hs,
	}, nil
}

// IsHoliday reports whether d is marked on this calendar version.
func (c *Calendar) IsHoliday(d Date) bool {
	_, ok := c.Holidays[d.String()]
	return ok
}

// ScheduleResult explains how an original local reading was scheduled.
type ScheduleResult struct {
	Instant      time.Time // absolute dispatch instant (UTC)
	BusinessDate Date      // business date whose window contains Instant
	CalendarVer  int
	GapAdjusted  bool
}

// Schedule resolves an original local wall-clock reading against this
// calendar version and returns the absolute instant at which the message may
// be dispatched.
//
// Rules:
//  1. The local reading is resolved through the zone (DST gaps are adjusted
//     forward, repeated readings obey Fold).
//  2. Business dates that are holidays or weekend days are skipped to the
//     next eligible business date; the window of that date is then applied.
//  3. An instant before the window start moves to the start; an instant at or
//     after the window end moves to the next business date's window start.
//  4. maxLate bounds how late relative to the ORIGINAL resolved instant the
//     dispatch may be: if no eligible window opens within the bound,
//     ErrExpired is returned (the caller marks the message expired).
func (c *Calendar) Schedule(original LocalClock, maxLate time.Duration) (ScheduleResult, error) {
	first := c.Zone.Instant(original)
	cursor := c.Zone.Local(first.Instant).Date

	const maxIterations = 366 * 10
	for i := 0; i < maxIterations; i++ {
		// An overnight window that opened on the previous calendar day may
		// still be open in the early hours of cursor. An instant at or after
		// its end already missed that window and must roll forward.
		if c.Window.endsBeforeOrAtStart() {
			prev := cursor.AddDays(-1)
			if isWeekday(prev) && !c.IsHoliday(prev) {
				start := c.Zone.Instant(c.Window.startOf(prev)).Instant
				end := c.Zone.Instant(c.Window.endOf(prev)).Instant
				if !end.After(start) {
					return ScheduleResult{}, errors.New("delayq: calendar window has non-positive duration after zone resolution")
				}
				if !first.Instant.Before(start) && first.Instant.Before(end) {
					return c.bounded(original, ScheduleResult{
						Instant:      first.Instant,
						BusinessDate: prev,
						CalendarVer:  c.Version,
						GapAdjusted:  first.GapAdjusted,
					}, maxLate)
				}
			}
		}

		start := c.Zone.Instant(c.Window.startOf(cursor)).Instant
		end := c.Zone.Instant(c.Window.endOf(cursor)).Instant
		if !end.After(start) {
			return ScheduleResult{}, errors.New("delayq: calendar window has non-positive duration after zone resolution")
		}

		switch {
		case first.Instant.Before(start):
			// Before this date's window: either this is a holiday/weekend and
			// skipped wholesale, or the message waits for window start.
			if !isWeekday(cursor) || c.IsHoliday(cursor) {
				cursor = c.nextBusinessDate(cursor)
				continue
			}
			return c.bounded(original, ScheduleResult{
				Instant:      start,
				BusinessDate: cursor,
				CalendarVer:  c.Version,
				GapAdjusted:  first.GapAdjusted,
			}, maxLate)
		case first.Instant.Before(end):
			if !isWeekday(cursor) || c.IsHoliday(cursor) {
				cursor = c.nextBusinessDate(cursor)
				continue
			}
			return c.bounded(original, ScheduleResult{
				Instant:      first.Instant,
				BusinessDate: cursor,
				CalendarVer:  c.Version,
				GapAdjusted:  first.GapAdjusted,
			}, maxLate)
		default:
			cursor = c.nextBusinessDate(cursor)
		}
	}
	return ScheduleResult{}, errors.New("delayq: scheduling did not converge (no business date in range)")
}

// bounded enforces the acceptable lateness range. Lateness is measured in
// local wall-clock coordinates between the ORIGINAL local reading carried by
// the message and the local reading of the chosen dispatch instant. Using
// absolute instants would double count the jumped offset on a DST gap.
func (c *Calendar) bounded(original LocalClock, r ScheduleResult, maxLate time.Duration) (ScheduleResult, error) {
	originalPseudo := original.pseudoInstant()
	scheduledPseudo := c.Zone.Local(r.Instant).pseudoInstant()
	lateness := time.Duration(scheduledPseudo - originalPseudo)
	if lateness < 0 {
		lateness = 0
	}
	if lateness > maxLate {
		return ScheduleResult{}, ErrExpired
	}
	return r, nil
}

func (c *Calendar) nextBusinessDate(d Date) Date {
	for {
		d = d.AddDays(1)
		if isWeekday(d) && !c.IsHoliday(d) {
			return d
		}
	}
}

func isWeekday(d Date) bool {
	w := d.Weekday()
	return w >= time.Monday && w <= time.Friday
}
