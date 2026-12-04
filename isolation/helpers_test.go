package isolation_test

import (
	"math/big"
	"testing"

	"lineisolation/isolation"
)

// ratMustString asserts an exact rational value in canonical form.
func ratMustString(t *testing.T, got *big.Rat, want string) {
	t.Helper()
	if got == nil {
		t.Fatalf("rational is nil, want %s", want)
	}
	if got.RatString() != want {
		t.Fatalf("rational = %s (%.6f), want exactly %s", got.RatString(), ratFloat(got), want)
	}
}

func ratFloat(x *big.Rat) float64 {
	if x == nil {
		return 0
	}
	f, _ := x.Float64()
	return f
}

// assignmentsEqual compares two gear assignments regardless of map order.
func assignmentsEqual(got, want isolation.Assignment) bool {
	if len(got) != len(want) {
		return false
	}
	for id, g := range want {
		if got[id] != g {
			return false
		}
	}
	return true
}

func assignmentCounter(a isolation.Assignment, order []isolation.ComponentID) int {
	counter := 0
	for i, id := range order {
		if a[id] == isolation.Gear1 {
			counter |= 1 << i
		}
	}
	return counter
}
