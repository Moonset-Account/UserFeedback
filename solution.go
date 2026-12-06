package framesched

import (
	"fmt"
	"strings"
)

// VerifySolution independently re-checks a solution against the problem.
// It is used by Solve as a final self-check and by callers/tests that build
// schedules themselves. It returns the first violation found (or nil).
//
// Checks: structure/length, per-station quotas, cyclic guard at every U<->D
// change including the frame wrap, cyclic maximum service gap, anchor pin,
// and every adjacency edge at every slot. It also recomputes and compares
// the reported MaxServiceGap/MaxIdleRun.
func VerifySolution(p Problem, s *Solution) error {
	if s == nil {
		return &InvalidInputError{Field: "Solution", Value: nil, Reason: "nil solution"}
	}
	if err := ValidateProblem(p); err != nil {
		return err
	}
	L := s.FrameLen
	if L < 1 {
		return fmt.Errorf("framesched: solution FrameLen=%d must be >= 1", L)
	}
	if len(s.Stations) != len(p.Stations) {
		return fmt.Errorf("framesched: solution has %d station schedules, problem has %d",
			len(s.Stations), len(p.Stations))
	}

	bySpec := make(map[string]StationSpec, len(p.Stations))
	for i := range p.Stations {
		spec := p.Stations[i]
		bySpec[spec.ID] = spec
		ss := &s.Stations[i]
		if ss.ID != spec.ID {
			return fmt.Errorf("framesched: station schedule at index %d has id %q, want %q", i, ss.ID, spec.ID)
		}
		if len(ss.Dir) != L {
			return fmt.Errorf("framesched: station %s has %d slots, frame length is %d", spec.ID, len(ss.Dir), L)
		}

		pat, err := analyzePattern(ss.Dir, spec)
		if err != nil {
			return err
		}
		if pat.CountUplink != ss.CountUplink || pat.CountDownlink != ss.CountDownlink || pat.CountIdle != ss.CountIdle {
			return fmt.Errorf("framesched: station %s reported counts U=%d D=%d I=%d but grid has U=%d D=%d I=%d",
				spec.ID, ss.CountUplink, ss.CountDownlink, ss.CountIdle,
				pat.CountUplink, pat.CountDownlink, pat.CountIdle)
		}
		if pat.MaxServiceGap != ss.MaxServiceGap {
			return fmt.Errorf("framesched: station %s reported MaxServiceGap=%d but actual is %d",
				spec.ID, ss.MaxServiceGap, pat.MaxServiceGap)
		}
		if pat.MaxIdleRun != ss.MaxIdleRun {
			return fmt.Errorf("framesched: station %s reported MaxIdleRun=%d but actual is %d",
				spec.ID, ss.MaxIdleRun, pat.MaxIdleRun)
		}

		if a := spec.Anchor; a != nil {
			if a.Slot >= L {
				return fmt.Errorf("framesched: anchor of station %s at slot %d is outside frame length %d",
					spec.ID, a.Slot, L)
			}
			if got := ss.Dir[a.Slot]; got != a.Dir {
				return fmt.Errorf("framesched: anchor violated for station %s at slot %d: got %s, want %s",
					spec.ID, a.Slot, got, a.Dir)
			}
		}
		if s.ByID != nil {
			ptr, ok := s.ByID[spec.ID]
			if !ok || ptr != ss {
				return fmt.Errorf("framesched: ByID entry for station %s is missing or not aliasing Stations", spec.ID)
			}
		}
	}

	index := make(map[string][]Direction, len(s.Stations))
	for i := range s.Stations {
		index[s.Stations[i].ID] = s.Stations[i].Dir
	}
	for _, e := range p.Edges {
		a := index[e.A]
		b := index[e.B]
		if len(a) != L || len(b) != L {
			return fmt.Errorf("framesched: edge %s-%s has inconsistent slot length", e.A, e.B)
		}
		for t := 0; t < L; t++ {
			if opposite(a[t], b[t]) {
				return fmt.Errorf("framesched: adjacency violation on edge %s-%s at slot %d: %s vs %s",
					e.A, e.B, t, a[t], b[t])
			}
		}
	}
	return nil
}

// Grid returns the slot matrix in Problem.Stations order: grid[i][t] is the
// direction of station i at slot t.
func (s *Solution) Grid() [][]Direction {
	out := make([][]Direction, len(s.Stations))
	for i := range s.Stations {
		out[i] = append([]Direction(nil), s.Stations[i].Dir...)
	}
	return out
}

// String renders an ASCII grid with a slot header and per-station statistics.
// Example (L=4):
//
//	frame length: 4 (shortest feasible)
//	slot:            0 1 2 3
//	S1:              U I D I   maxServiceGap=2 maxIdleRun=1
func (s *Solution) String() string {
	var b strings.Builder
	fmt.Fprintf(&b, "frame length: %d", s.FrameLen)
	if len(s.LengthsTried) > 0 && s.LengthsTried[len(s.LengthsTried)-1] == s.FrameLen {
		b.WriteString(" (shortest feasible within cap)")
	}
	b.WriteByte('\n')

	// Column width for the slot index header.
	var header strings.Builder
	header.WriteString("slot:        ")
	for t := 0; t < s.FrameLen; t++ {
		fmt.Fprintf(&header, " %d", t)
	}
	b.WriteString(header.String())
	b.WriteByte('\n')

	for _, ss := range s.Stations {
		fmt.Fprintf(&b, "%-12s", ss.ID+":")
		for _, d := range ss.Dir {
			fmt.Fprintf(&b, " %s", d)
		}
		fmt.Fprintf(&b, "   maxServiceGap=%d maxIdleRun=%d (U=%d D=%d I=%d)\n",
			ss.MaxServiceGap, ss.MaxIdleRun, ss.CountUplink, ss.CountDownlink, ss.CountIdle)
	}
	return strings.TrimRight(b.String(), "\n")
}
