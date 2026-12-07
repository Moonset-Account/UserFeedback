package offlinecorrection

import (
	"fmt"
	"sort"
	"time"
)

// intervalAt returns the planned interval that governs the gap leaving a
// planned moment at logical offset logical. The segment with the greatest
// Start <= logical wins; if logical is before the first segment start (only
// possible if the first Start is positive, which validation rejects), the
// first segment interval is returned.
func intervalAt(segments []IntervalSegment, logical time.Duration) time.Duration {
	interval := segments[0].Interval
	for _, seg := range segments {
		if seg.Start <= logical {
			interval = seg.Interval
		} else {
			break
		}
	}
	return interval
}

// resolvedPause is a pause with its zero NewOrigin defaulted to End and a
// sorted order.
type resolvedPause struct {
	pause     Pause
	newOrigin time.Time
}

func resolvePauses(pauses []Pause) ([]resolvedPause, error) {
	out := make([]resolvedPause, 0, len(pauses))
	for i, p := range pauses {
		if p.Start.IsZero() || p.End.IsZero() {
			return nil, fmt.Errorf("pause #%d has zero Start or End", i)
		}
		if !p.Start.Before(p.End) {
			return nil, fmt.Errorf("pause [%s, %s) is empty or reversed", p.Start, p.End)
		}
		no := p.NewOrigin
		if no.IsZero() {
			no = p.End
		}
		if no.Before(p.End) {
			return nil, fmt.Errorf("pause ends at %s but NewOrigin is %s (must be >= End)", p.End, no)
		}
		out = append(out, resolvedPause{pause: p, newOrigin: no})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].pause.Start.Before(out[j].pause.Start) })
	// Non-overlap check on the half-open intervals [Start, End).
	for i := 1; i < len(out); i++ {
		if out[i].pause.Start.Before(out[i-1].pause.End) {
			return nil, fmt.Errorf("pauses overlap: [%s,%s) and [%s,%s)",
				out[i-1].pause.Start, out[i-1].pause.End,
				out[i].pause.Start, out[i].pause.End)
		}
	}
	return out, nil
}

// validateSchedule checks one client schedule and returns its resolved
// pauses.
func validateSchedule(cs ClientSchedule) ([]resolvedPause, error) {
	if cs.ClientID == "" {
		return nil, fmt.Errorf("schedule with empty ClientID")
	}
	if cs.Origin.IsZero() {
		return nil, fmt.Errorf("client %q: Origin is zero", cs.ClientID)
	}
	if len(cs.Segments) == 0 {
		return nil, fmt.Errorf("client %q: at least one IntervalSegment is required", cs.ClientID)
	}
	if cs.Segments[0].Start != 0 {
		return nil, fmt.Errorf("client %q: first segment Start must be 0, got %s", cs.ClientID, cs.Segments[0].Start)
	}
	for i, seg := range cs.Segments {
		if seg.Start < 0 {
			return nil, fmt.Errorf("client %q: segment %d has negative Start %s", cs.ClientID, i, seg.Start)
		}
		if seg.Interval <= 0 {
			return nil, fmt.Errorf("client %q: segment %d has non-positive Interval %s", cs.ClientID, i, seg.Interval)
		}
		if i > 0 && seg.Start <= cs.Segments[i-1].Start {
			return nil, fmt.Errorf("client %q: segment Starts must be strictly increasing (index %d)", cs.ClientID, i)
		}
	}
	rp, err := resolvePauses(cs.Pauses)
	if err != nil {
		return nil, fmt.Errorf("client %q: %w", cs.ClientID, err)
	}
	// The Origin must not lie strictly inside a pause interval. Equality with
	// a pause Start is representable (that first tick is suppressed by the
	// pause); a pause entirely before Origin is skipped by the plan builder.
	for _, p := range rp {
		if p.pause.Start.Before(cs.Origin) && cs.Origin.Before(p.pause.End) {
			return nil, fmt.Errorf("client %q: Origin %s lies inside pause [%s, %s)",
				cs.ClientID, cs.Origin, p.pause.Start, p.pause.End)
		}
	}
	// Each pause's agreed new origin must not lie strictly inside any pause
	// interval (boundary equality is handled as a leg transition).
	for _, p := range rp {
		no := p.newOrigin
		for _, q := range rp {
			if q.pause.Start.Before(no) && no.Before(q.pause.End) {
				return nil, fmt.Errorf("client %q: NewOrigin %s of pause starting %s lies inside pause [%s, %s)",
					cs.ClientID, no, p.pause.Start, q.pause.Start, q.pause.End)
			}
		}
	}
	return rp, nil
}

// buildPlan reconstructs the planned initiation ticks for one client up to
// and including horizon.
//
// The timeline is split into legs by pauses. Leg 0 is anchored at
// cs.Origin with logical offset 0 at its first tick. Each pause terminates
// the current leg at its Start: the first walk candidate at or after
// pause.Start ends the leg (candidates inside [Start,End) are counted as
// pause-suppressed). The next leg is anchored at the pause's resolved
// NewOrigin and restarts the logical clock at zero.
func buildPlan(cs ClientSchedule, pauses []resolvedPause, horizon time.Time) (ticks []PlannedTick, suppressed int) {
	anchor := cs.Origin
	leg := 0
	pi := 0

	for {
		// Skip pauses already fully before the current anchor (can happen when
		// a NewOrigin jumps past a later... pauses are sorted and
		// non-overlapping, and anchors advance to NewOrigin >= End, so usually
		// pi points at the terminating pause; this keeps the loop robust).
		for pi < len(pauses) && !pauses[pi].pause.End.After(anchor) {
			pi++
		}

		var stopAt time.Time
		hasStop := false
		// The terminating pause is the next sorted pause whose Start is at or
		// after the leg anchor. (An anchor strictly inside a pause is rejected
		// by validation; Start == anchor is the inclusive pause boundary and
		// its first candidate is suppressed.)
		if pi < len(pauses) && !pauses[pi].pause.Start.Before(anchor) {
			stopAt = pauses[pi].pause.Start
			hasStop = true
		}

		logical := time.Duration(0)
		for {
			at := anchor.Add(logical)
			if at.After(horizon) {
				return ticks, suppressed
			}
			if hasStop && !at.Before(stopAt) {
				// First candidate at/after the pause start: terminate this leg.
				// Count candidates that actually fall inside the pause as
				// suppressed planned moments.
				p := pauses[pi]
				candidate := logical
				for {
					candAt := anchor.Add(candidate)
					if !candAt.Before(p.pause.End) {
						break
					}
					if !candAt.Before(p.pause.Start) {
						suppressed++
					}
					candidate += intervalAt(cs.Segments, candidate)
				}
				break
			}
			ticks = append(ticks, PlannedTick{
				ClientID: cs.ClientID,
				At:       at,
				Logical:  logical,
				Leg:      leg,
				Origin:   anchor,
			})
			logical += intervalAt(cs.Segments, logical)
		}

		if pi >= len(pauses) {
			return ticks, suppressed
		}
		// Start the next leg at the input-agreed new origin.
		anchor = pauses[pi].newOrigin
		pi++
		leg++
	}
}

// windowIndex returns the floor-aligned index of t relative to base for a
// fixed window width. Negative times before base yield negative indices.
func windowIndex(base, t time.Time, width time.Duration) int64 {
	d := t.Sub(base)
	q := int64(d / width) // Go truncates toward zero
	if d < 0 && d%width != 0 {
		q--
	}
	return q
}

// windowBounds returns the exclusive-end bounds of window index.
func windowBounds(base time.Time, width time.Duration, index int64) (start, end time.Time) {
	start = base.Add(time.Duration(index) * width)
	end = start.Add(width)
	return start, end
}
