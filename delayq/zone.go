package delayq

import (
	"fmt"
	"sort"
	"time"
)

// Transition describes one offset change of a synthetic zone, applied at the
// absolute UTC instant At. OffsetBefore applies to instants strictly before
// At; OffsetAt and after apply OffsetAfter.
type Transition struct {
	At           time.Time
	OffsetBefore time.Duration
	OffsetAfter  time.Duration
}

// Zone is a deterministic, tzdata-independent timezone built from explicit
// offset transitions. It exists to simulate DST gaps (spring forward) and
// repeated local times (fall back) in tests.
type Zone struct {
	name        string
	baseOffset  time.Duration
	transitions []Transition
}

// NewZone builds a zone. baseOffset is the offset before the first
// transition; transitions may be supplied in any order and are sorted by At.
func NewZone(name string, baseOffset time.Duration, transitions ...Transition) *Zone {
	ts := make([]Transition, len(transitions))
	copy(ts, transitions)
	sort.SliceStable(ts, func(i, j int) bool { return ts[i].At.Before(ts[j].At) })
	return &Zone{name: name, baseOffset: baseOffset, transitions: ts}
}

// Name returns the zone's symbolic name.
func (z *Zone) Name() string { return z.name }

// OffsetAt returns the zone's UTC offset at absolute instant t.
func (z *Zone) OffsetAt(t time.Time) time.Duration {
	off := z.baseOffset
	for _, tr := range z.transitions {
		if !t.Before(tr.At) {
			off = tr.OffsetAfter
		} else {
			break
		}
	}
	return off
}

// ResolveKind classifies the result of resolving a local wall-clock value.
type ResolveKind int

const (
	// ResolveNormal: the local time exists exactly once.
	ResolveNormal ResolveKind = iota
	// ResolveGap: the local time never occurs (skipped by a forward jump);
	// the instant is adjusted forward per the zone's gap policy.
	ResolveGap
	// ResolveRepeated: the local time occurs twice (fallback); Fold selects
	// which occurrence is meant.
	ResolveRepeated
)

// Resolve explains how a local clock value was mapped to an absolute instant.
type Resolve struct {
	Kind        ResolveKind
	Instant     time.Time
	ChosenOff   time.Duration
	GapAdjusted bool // true when the requested local time did not exist
}

func (r Resolve) String() string {
	switch r.Kind {
	case ResolveGap:
		return fmt.Sprintf("gap(adjusted to %s, off=%s)", r.Instant.Format(time.RFC3339), r.ChosenOff)
	case ResolveRepeated:
		return fmt.Sprintf("repeated(%s, off=%s)", r.Instant.Format(time.RFC3339), r.ChosenOff)
	default:
		return fmt.Sprintf("normal(%s, off=%s)", r.Instant.Format(time.RFC3339), r.ChosenOff)
	}
}

// Instant maps a local wall-clock reading to an absolute UTC instant.
//
// Resolution policy:
//   - If the reading exists under exactly one offset, that instant is used.
//   - If it exists under two offsets (repeated hour on fallback), Fold
//     selects: Fold==0 picks the first (earlier, summer offset) occurrence,
//     Fold==1 picks the second (later, winter offset) occurrence.
//   - If it exists under neither (gap on spring forward), the reading is
//     pushed forward to the first valid instant (the transition instant
//     expressed in the new offset) and marked GapAdjusted.
func (z *Zone) Instant(l LocalClock) Resolve {
	pseudo := l.pseudoInstant()

	// Find every transition whose local wall-clock neighborhood contains the
	// reading, i.e. the reading lies between the local readings of the
	// transition expressed with each adjacent offset.
	for _, tr := range z.transitions {
		beforeLocal := localFromInstant(tr.At, tr.OffsetBefore).pseudoInstant()
		afterLocal := localFromInstant(tr.At, tr.OffsetAfter).pseudoInstant()

		lo, hi := beforeLocal, afterLocal
		if lo > hi {
			lo, hi = hi, lo
		}

		if pseudo < lo || pseudo >= hi {
			continue
		}

		if afterLocal > beforeLocal {
			// Forward jump: readings in [beforeLocal, afterLocal) never exist.
			return Resolve{
				Kind:        ResolveGap,
				Instant:     tr.At,
				ChosenOff:   tr.OffsetAfter,
				GapAdjusted: true,
			}
		}

		// Backward jump: readings in [afterLocal, beforeLocal) exist twice.
		first := time.Unix(0, pseudo-tr.OffsetBefore.Nanoseconds()).UTC()
		second := time.Unix(0, pseudo-tr.OffsetAfter.Nanoseconds()).UTC()
		if l.Fold == 0 {
			return Resolve{Kind: ResolveRepeated, Instant: first, ChosenOff: tr.OffsetBefore}
		}
		return Resolve{Kind: ResolveRepeated, Instant: second, ChosenOff: tr.OffsetAfter}
	}

	// Unique reading: invert whichever offset is in effect at the candidate.
	candidate := time.Unix(0, pseudo-z.baseOffset.Nanoseconds()).UTC()
	off := z.OffsetAt(candidate)
	return Resolve{
		Kind:      ResolveNormal,
		Instant:   time.Unix(0, pseudo-off.Nanoseconds()).UTC(),
		ChosenOff: off,
	}
}

// Local converts an absolute UTC instant back into a local wall-clock reading.
func (z *Zone) Local(t time.Time) LocalClock {
	t = t.UTC()
	return localFromInstant(t, z.OffsetAt(t))
}
