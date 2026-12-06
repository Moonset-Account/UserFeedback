package tensorplan_test

import (
	"reflect"
	"testing"

	"tensorplan"
)

func TestBroadcastShapeAlignmentBetweenRanks(t *testing.T) {
	source := tensorplan.View{
		Shape:   []int{2, 2},
		Offset:  0,
		Strides: []int{2, 1},
	}
	// The destination has rank one. Right-aligned broadcasting treats its
	// missing leading dimension as extent one with no stride contribution, so
	// its addresses repeat [4, 5] for the two output rows.
	destination := tensorplan.View{
		Shape:   []int{2},
		Offset:  4,
		Strides: []int{1},
	}

	pairs := mustPairs(t, source, destination)
	wantPairs := []tensorplan.Pair{
		{Source: 0, Destination: 4},
		{Source: 1, Destination: 5},
		{Source: 2, Destination: 4},
		{Source: 3, Destination: 5},
	}
	if !reflect.DeepEqual(pairs, wantPairs) {
		t.Fatalf("pairs = %+v, want %+v", pairs, wantPairs)
	}

	plan, err := tensorplan.PlanViewCopy(source, destination, 0)
	if err != nil {
		t.Fatalf("PlanViewCopy() error = %v", err)
	}
	wantOperations := []tensorplan.Operation{
		tensorplan.CopyOp(2, 4), // last row-major write to 4 owns source address 2
		tensorplan.CopyOp(3, 5), // last row-major write to 5 owns source address 3
	}
	if !reflect.DeepEqual(plan.Operations, wantOperations) {
		t.Fatalf("operations = %v, want %v", plan.Operations, wantOperations)
	}
	verifyPlan(t, pairs, plan)
}

func TestSignedStrideBoundsRemainInSyntheticRange(t *testing.T) {
	view := tensorplan.View{
		Shape:   []int{4, 3},
		Offset:  20,
		Strides: []int{-3, 2},
	}
	lo, hi, err := view.Bounds()
	if err != nil {
		t.Fatal(err)
	}
	// Row contributions: first dim spans -9..0, second spans 0..4.
	if lo != 11 || hi != 24 {
		t.Fatalf("bounds = (%d,%d), want (11,24)", lo, hi)
	}

	pairs := mustPairs(t, view, view)
	for i, pair := range pairs {
		if pair.Source < lo || pair.Source > hi {
			t.Fatalf("pair %d address %d outside bounds (%d,%d)", i, pair.Source, lo, hi)
		}
	}
}
