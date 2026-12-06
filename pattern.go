package framesched

import "fmt"

// Pattern is one fully assigned cyclic slot sequence for one station,
// together with the cyclic statistics requested by the problem output.
type Pattern struct {
	// Dir has length L; Dir[t] is the direction of slot t.
	Dir []Direction

	CountUplink   int
	CountDownlink int
	CountIdle     int

	// MaxIdleRun is the longest consecutive run of Idle slots on the cycle,
	// including the run that crosses the frame-end -> frame-start boundary.
	MaxIdleRun int

	// MaxServiceGap is the maximum cyclic distance (in slot steps) between
	// two consecutive service (U/D) slots. A run of k idle slots between
	// services corresponds to distance k+1.
	MaxServiceGap int
}

// analyzePattern validates a complete cyclic sequence against the station's
// own requirements (quotas, guard at every U<->D change including wrap,
// and the maximum service gap including wrap) and returns its statistics.
// It is the independent gate used both by the enumerator and by Verify.
func analyzePattern(dir []Direction, s StationSpec) (Pattern, error) {
	L := len(dir)
	p := Pattern{Dir: append([]Direction(nil), dir...)}

	firstPos, lastPos := -1, -1
	var firstDir, lastDir Direction
	prevPos := -1
	var prevDir Direction

	idleRun := 0
	maxLinearIdle := 0
	maxGap := 0

	for t, d := range dir {
		if !d.Valid() {
			return p, fmt.Errorf("station %s slot %d: invalid direction %d", s.ID, t, d)
		}
		switch d {
		case Uplink:
			p.CountUplink++
		case Downlink:
			p.CountDownlink++
		case Idle:
			p.CountIdle++
			idleRun++
			if idleRun > maxLinearIdle {
				maxLinearIdle = idleRun
			}
		}

		if d == Uplink || d == Downlink {
			if firstPos == -1 {
				firstPos = t
				firstDir = d
			}
			if prevPos != -1 {
				gap := t - prevPos // distance between consecutive service slots
				if gap > maxGap {
					maxGap = gap
				}
				idleBetween := gap - 1
				if gap > s.MaxServiceGap {
					return p, fmt.Errorf(
						"station %s: service gap %d slots between slots %d and %d exceeds MaxServiceGap=%d",
						s.ID, gap, prevPos, t, s.MaxServiceGap)
				}
				if prevDir != d && idleBetween < s.GuardSlots {
					return p, fmt.Errorf(
						"station %s: direction change %s@%d -> %s@%d needs %d idle guard slots but only %d are present",
						s.ID, prevDir, prevPos, d, t, s.GuardSlots, idleBetween)
				}
			}
			prevPos = t
			prevDir = d
			lastPos = t
			lastDir = d
			idleRun = 0
		}
	}

	if p.CountUplink < s.MinUplink {
		return p, fmt.Errorf("station %s: uplink quota %d < minimum %d", s.ID, p.CountUplink, s.MinUplink)
	}
	if p.CountDownlink < s.MinDownlink {
		return p, fmt.Errorf("station %s: downlink quota %d < minimum %d", s.ID, p.CountDownlink, s.MinDownlink)
	}
	if firstPos == -1 {
		return p, fmt.Errorf("station %s: sequence has no service slot", s.ID)
	}

	// Cyclic boundary: last service -> first service, crossing L-1 -> 0.
	wrapGap := L - lastPos + firstPos
	wrapIdle := wrapGap - 1
	if wrapGap > maxGap {
		maxGap = wrapGap
	}
	if wrapGap > s.MaxServiceGap {
		return p, fmt.Errorf(
			"station %s: wrap-around service gap %d (slots %d -> %d across frame end) exceeds MaxServiceGap=%d",
			s.ID, wrapGap, lastPos, firstPos, s.MaxServiceGap)
	}
	if lastDir != firstDir && wrapIdle < s.GuardSlots {
		return p, fmt.Errorf(
			"station %s: wrap-around direction change %s@%d -> %s@%d needs %d idle guard slots but only %d cross the frame boundary",
			s.ID, lastDir, lastPos, firstDir, firstPos, s.GuardSlots, wrapIdle)
	}

	p.MaxServiceGap = maxGap
	p.MaxIdleRun = maxInt(maxLinearIdle, wrapIdle)
	maxIdleAllowed := s.MaxServiceGap - 1
	if p.MaxIdleRun > maxIdleAllowed {
		return p, fmt.Errorf(
			"station %s: longest cyclic idle run %d exceeds allowed %d (MaxServiceGap=%d)",
			s.ID, p.MaxIdleRun, maxIdleAllowed, s.MaxServiceGap)
	}
	return p, nil
}

// patternVisitor is invoked for every complete valid pattern. Returning true
// stops enumeration early.
type patternVisitor func(Pattern) bool

// enumeratePatterns enumerates every length-L cyclic sequence for station s
// that satisfies the station's own constraints and the per-slot direction
// masks allow[t] (bit set => direction permitted at that slot; masks encode
// anchor pins and already-assigned adjacency neighbors).
//
// Enumeration is complete: incremental pruning only removes prefixes that
// cannot satisfy a hard bound (quota remaining slots, idle-run ceiling,
// guard/gap at a closed change), and every leaf passes analyzePattern which
// performs the full cyclic check. The return value is true iff the visitor
// asked to stop after accepting a pattern.
func enumeratePatterns(L int, s StationSpec, allow []slotMask, visit patternVisitor) bool {
	dirs := make([]Direction, L)

	var countU, countD int
	st := genState{lastPos: -1, lastDir: Idle, idleRun: 0}
	maxIdleAllowed := s.MaxServiceGap - 1

	var dfs func(t int) bool
	dfs = func(t int) bool {
		if t == L {
			pat, err := analyzePattern(dirs, s)
			if err != nil {
				return false
			}
			return visit(pat)
		}

		remainingAfter := L - t - 1
		for _, d := range candidateDirections(allow[t]) {
			dirs[t] = d

			// Snapshot mutable prefix state for undo.
			saved := st
			savedU, savedD := countU, countD
			pruned := false

			switch d {
			case Uplink:
				countU++
			case Downlink:
				countD++
			case Idle:
				st.idleRun++
				if st.idleRun > maxIdleAllowed {
					pruned = true
				}
			}

			if !pruned && (countU+remainingAfter < s.MinUplink || countD+remainingAfter < s.MinDownlink) {
				pruned = true
			}

			if !pruned && (d == Uplink || d == Downlink) {
				if st.lastPos >= 0 {
					gap := t - st.lastPos
					if gap > s.MaxServiceGap {
						pruned = true
					} else if st.lastDir != d && st.idleRun < s.GuardSlots {
						pruned = true
					}
				}
				if !pruned {
					st.lastPos = t
					st.lastDir = d
					st.idleRun = 0
				}
			}

			if !pruned && dfs(t+1) {
				return true
			}

			// Undo.
			st = saved
			countU, countD = savedU, savedD
		}
		return false
	}

	return dfs(0)
}

// hasPattern reports whether at least one valid pattern exists under masks.
func hasPattern(L int, s StationSpec, allow []slotMask) bool {
	return enumeratePatterns(L, s, allow, func(Pattern) bool { return true })
}

// candidateDirections returns the allowed directions in deterministic
// preference order: Uplink, Downlink, Idle.
func candidateDirections(m slotMask) []Direction {
	out := make([]Direction, 0, 3)
	if m&maskUplink != 0 {
		out = append(out, Uplink)
	}
	if m&maskDownlink != 0 {
		out = append(out, Downlink)
	}
	if m&maskIdle != 0 {
		out = append(out, Idle)
	}
	return out
}

type genState struct {
	lastPos int
	lastDir Direction
	idleRun int
}

func maxInt(a, b int) int {
	if a > b {
		return a
	}
	return b
}
