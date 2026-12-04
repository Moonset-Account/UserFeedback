// Package predlock implements a replayable predicate lock manager for an
// ordered-key storage engine.
//
// The manager is event-sourced: every state change is an Event applied through
// Manager.Apply, and every step produces a StepResult describing which
// transactions may proceed and which query predicates still block each waiter.
// The recorded event log can be replayed deterministically with Manager.Replay
// or ReplayScript.
//
// Conflict decisions are made exclusively against logical range predicates
// (including the open/closed state of both endpoints) and exact candidate keys
// of write intentions. Physical leaf-page topology events (key deletion, leaf
// split, leaf merge) are recorded as part of the replay but never weaken or
// rewrite already registered read constraints.
package predlock

import (
	"fmt"
	"strings"
)

// Key is an ordered storage key. The lock manager only relies on the ordering
// relation; the synthetic validation data uses signed 64-bit integer keys.
type Key int64

// Compare returns -1 if k < other, 0 if equal, 1 if k > other.
func (k Key) Compare(other Key) int {
	switch {
	case k < other:
		return -1
	case k > other:
		return 1
	default:
		return 0
	}
}

// String renders the key in its canonical decimal form.
func (k Key) String() string { return fmt.Sprintf("%d", int64(k)) }

// Bound describes one endpoint of a logical range.
//
// Open == false means the endpoint is inclusive (a closed bracket, e.g.
// ">=" / "<="); Open == true means the endpoint is exclusive (an open bracket,
// e.g. ">" / "<").
type Bound struct {
	Key  Key  `json:"key"`
	Open bool `json:"open"`
}

// Predicate is a logical range condition over ordered keys.
//
// A predicate with neither bound set matches every key. A zero Predicate{}
// therefore denotes the whole key space; use the Range/LowRange/HighRange/
// Equal constructors to express explicit conditions.
type Predicate struct {
	HasLow  bool  `json:"hasLow"`
	Low     Bound `json:"low"`
	HasHigh bool  `json:"hasHigh"`
	High    Bound `json:"high"`
}

// All returns a predicate covering the whole ordered key space.
func All() Predicate { return Predicate{} }

// Range builds a bounded range. lowOpen/highOpen select exclusive endpoints
// (true => ">" / "<", false => ">=" / "<=").
func Range(low Key, lowOpen bool, high Key, highOpen bool) Predicate {
	return Predicate{
		HasLow:  true,
		Low:     Bound{Key: low, Open: lowOpen},
		HasHigh: true,
		High:    Bound{Key: high, Open: highOpen},
	}
}

// LowRange builds a predicate with only a lower bound: key >= low (or > low
// when lowOpen is true).
func LowRange(low Key, lowOpen bool) Predicate {
	return Predicate{HasLow: true, Low: Bound{Key: low, Open: lowOpen}}
}

// HighRange builds a predicate with only an upper bound: key <= high (or
// < high when highOpen is true).
func HighRange(high Key, highOpen bool) Predicate {
	return Predicate{HasHigh: true, High: Bound{Key: high, Open: highOpen}}
}

// Equal builds the point predicate key == k.
func Equal(k Key) Predicate { return Range(k, false, k, false) }

// Matches reports whether candidate key k satisfies the predicate, honoring
// the open/closed state of both endpoints.
func (p Predicate) Matches(k Key) bool {
	if p.HasLow {
		c := k.Compare(p.Low.Key)
		if p.Low.Open {
			// Strict lower bound: k > low.
			if c <= 0 {
				return false
			}
		} else {
			// Inclusive lower bound: k >= low.
			if c < 0 {
				return false
			}
		}
	}
	if p.HasHigh {
		c := k.Compare(p.High.Key)
		if p.High.Open {
			// Strict upper bound: k < high.
			if c >= 0 {
				return false
			}
		} else {
			// Inclusive upper bound: k <= high.
			if c > 0 {
				return false
			}
		}
	}
	return true
}

// String renders the predicate using bracket notation, e.g. "[10, 20)",
// "(10, 30]", "[10, +inf)" or "ALL".
func (p Predicate) String() string {
	if !p.HasLow && !p.HasHigh {
		return "ALL"
	}
	var b strings.Builder
	if p.HasLow {
		if p.Low.Open {
			b.WriteByte('(')
		} else {
			b.WriteByte('[')
		}
		b.WriteString(p.Low.Key.String())
	} else {
		b.WriteString("(-inf")
	}
	b.WriteString(", ")
	if p.HasHigh {
		b.WriteString(p.High.Key.String())
		if p.High.Open {
			b.WriteByte(')')
		} else {
			b.WriteByte(']')
		}
	} else {
		b.WriteString("+inf)")
	}
	return b.String()
}
