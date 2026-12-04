// Package isolation implements exact line-isolation accounting for the
// acceptance communication-matrix review.
//
// The input is a small family of directed acyclic mixing topologies (stable
// routes plus the brief coexistence state while switching two routes),
// rational signed transmission coefficients per frequency band, and at most
// twelve physical two-position calibration components whose single gear is
// shared by every path and every band that references the component.
//
// For every external port the package sums the signed gains of all
// source-to-port paths (opposite-polarity branches may cancel), exhaustively
// evaluates all 2^k common gear combinations (k <= 12), reports the worst
// absolute gain per port/band with the exact over-limit status, and returns
// a concrete, genuinely attainable common gear combination that satisfies
// every ceiling.
//
// All arithmetic is exact rational arithmetic via math/big; no floating
// point is used for decisions.
package isolation

import (
	"math/big"
	"sort"
)

// Q returns the exact signed rational p/q. A zero denominator is a
// construction-time error in synthetic coefficient tables and panics.
func Q(num, den int64) *big.Rat {
	if den == 0 {
		panic("isolation: Q: rational denominator must not be zero")
	}
	return big.NewRat(num, den)
}

// QInt returns the exact integer rational n/1.
func QInt(n int64) *big.Rat { return big.NewRat(n, 1) }

func ratClone(x *big.Rat) *big.Rat {
	if x == nil {
		return new(big.Rat)
	}
	return new(big.Rat).Set(x)
}

func ratMul(a, b *big.Rat) *big.Rat { return new(big.Rat).Mul(a, b) }

func ratAdd(a, b *big.Rat) *big.Rat { return new(big.Rat).Add(a, b) }

func ratAbs(x *big.Rat) *big.Rat { return new(big.Rat).Abs(x) }

// RatString renders an exact rational in canonical form ("3/4", "-1/2",
// "2"). A nil rational is rendered as "0".
func RatString(x *big.Rat) string {
	if x == nil {
		return "0"
	}
	return x.RatString()
}

// RatApprox returns the nearest float64 approximation. It is intended for
// human-readable reports only; all pass/fail decisions use exact rationals.
func RatApprox(x *big.Rat) float64 {
	if x == nil {
		return 0
	}
	f, _ := x.Float64()
	return f
}

// GearString renders a calibration position as "0" or "1".
func GearString(g Gear) string {
	if g == Gear1 {
		return "1"
	}
	return "0"
}

// FormatAssignment renders a common gear combination in the component order
// supplied by the matrix, e.g. "C_BAL=0, C_PHASE=0, C_TAP=0, C_SW=1".
func FormatAssignment(order []ComponentID, a Assignment) string {
	if len(order) == 0 {
		return "{}"
	}
	out := ""
	for i, id := range order {
		if i > 0 {
			out += ", "
		}
		g, ok := a[id]
		if !ok {
			out += string(id) + "=<unset>"
			continue
		}
		out += string(id) + "=" + GearString(g)
	}
	return out
}

// FormatAssignmentSorted renders an assignment with component IDs sorted
// lexicographically.
func FormatAssignmentSorted(a Assignment) string {
	ids := make([]ComponentID, 0, len(a))
	for id := range a {
		ids = append(ids, id)
	}
	sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
	return FormatAssignment(ids, a)
}
