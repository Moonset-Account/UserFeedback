package clocksync

import (
	"errors"
	"fmt"
	"strings"
)

// ErrIncompatible is the sentinel wrapped by *IncompatibleError when the
// collected rounds cannot all be explained by one linear slave clock inside
// the supplied frequency interval with non-negative equal propagation.
//
// Use errors.Is(err, clocksync.ErrIncompatible) to detect material
// incompatibility. The library never silently drops a round to force a fit.
var ErrIncompatible = errors.New("clocksync: timing materials are incompatible")

// ErrNoSamples is returned by Solve when no complete round is available.
var ErrNoSamples = errors.New("clocksync: no complete timing samples")

// ErrInvalidFrequencyRange is returned when the rational frequency interval is
// nil, non-positive, or has Min > Max.
var ErrInvalidFrequencyRange = errors.New("clocksync: invalid frequency range")

// ErrInvalidField is returned by Collector.Add for an unknown Field value.
var ErrInvalidField = errors.New("clocksync: invalid receipt field")

// ConflictCode classifies why a set of materials is incompatible.
type ConflictCode int

const (
	// ConflictCollinearity means the corrected midpoint points
	// (H_i, Q_i) do not lie on one line Q = f*H + o.
	ConflictCollinearity ConflictCode = iota + 1
	// ConflictFrequency means the recovered frequency lies outside the
	// mandated rational interval.
	ConflictFrequency
	// ConflictPropagation means the equal one-way line propagation computed
	// for a round is negative.
	ConflictPropagation
	// ConflictBounds means the propagation constraints and the frequency
	// interval have an empty intersection.
	ConflictBounds
	// ConflictDuplicateRound means Solve received two samples with the same
	// round number (the Collector collapses these, but Solve is also a public
	// entry point).
	ConflictDuplicateRound
	// ConflictReceiptValue means a repeated receipt for the same
	// (round, field) carried a different value.
	ConflictReceiptValue
)

// String returns the stable, machine-readable name of a conflict code.
func (c ConflictCode) String() string {
	switch c {
	case ConflictCollinearity:
		return "collinearity"
	case ConflictFrequency:
		return "frequency_out_of_range"
	case ConflictPropagation:
		return "negative_propagation"
	case ConflictBounds:
		return "empty_feasible_interval"
	case ConflictDuplicateRound:
		return "duplicate_round"
	case ConflictReceiptValue:
		return "duplicate_receipt_value_conflict"
	default:
		return fmt.Sprintf("ConflictCode(%d)", int(c))
	}
}

// Conflict describes one concrete incompatibility. Round is the round number
// responsible (0 when the conflict is global, e.g. the frequency interval).
type Conflict struct {
	Code    ConflictCode
	Round   int64
	Message string
}

func (c Conflict) Error() string {
	if c.Round != 0 {
		return fmt.Sprintf("%s: round %d: %s", c.Code, c.Round, c.Message)
	}
	return fmt.Sprintf("%s: %s", c.Code, c.Message)
}

// IncompatibleError aggregates every conflict found while solving. It never
// discards rounds: all offending rounds are listed so a caller can act on the
// full material set instead of a cherry-picked subset.
type IncompatibleError struct {
	Reasons []Conflict
}

// Error implements error and lists all conflicts.
func (e *IncompatibleError) Error() string {
	var b strings.Builder
	b.WriteString(ErrIncompatible.Error())
	b.WriteString(": ")
	parts := make([]string, len(e.Reasons))
	for i, r := range e.Reasons {
		parts[i] = r.Error()
	}
	b.WriteString(strings.Join(parts, "; "))
	return b.String()
}

// Unwrap exposes ErrIncompatible for errors.Is.
func (e *IncompatibleError) Unwrap() error { return ErrIncompatible }

// HasRound reports whether the incompatibility list contains a conflict for
// the given round.
func (e *IncompatibleError) HasRound(round int64) bool {
	for _, r := range e.Reasons {
		if r.Round == round {
			return true
		}
	}
	return false
}

// Codes returns the distinct conflict codes present.
func (e *IncompatibleError) Codes() []ConflictCode {
	seen := map[ConflictCode]bool{}
	var out []ConflictCode
	for _, r := range e.Reasons {
		if !seen[r.Code] {
			seen[r.Code] = true
			out = append(out, r.Code)
		}
	}
	return out
}

// ReceiptConflictError is returned when the same (round, field) slot is fed
// two different values. An identical repeat is a harmless duplicate and is
// accepted (and counted) instead.
type ReceiptConflictError struct {
	Round    int64
	Field    Field
	Existing int64
	Incoming int64
}

func (e *ReceiptConflictError) Error() string {
	return fmt.Sprintf("%s: round %d field %s already holds %d, cannot overwrite with %d",
		ConflictReceiptValue, e.Round, e.Field, e.Existing, e.Incoming)
}

// Unwrap exposes ConflictReceiptValue via the conflict code only as a string;
// the error itself is returned directly from Collector.Add.
