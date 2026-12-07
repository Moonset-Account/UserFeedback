package sealcheck_test

import (
	"fmt"

	"sealcheck"
)

// ExampleSolve walks through the smallest useful verification: two arcs that
// complement each other around the circle under one shared rotation.
func ExampleSolve() {
	order := make([]rune, 12)
	for i := range order {
		order[i] = rune('a' + i)
	}
	tpl := sealcheck.Template{
		Order:       order, // a..l at graduations 0..11
		Graduations: []float64{0},
		Step:        30,
	}

	arcA := sealcheck.Arc{
		ID:             "A",
		DirectionKnown: true,
		Forward:        true,
		Slots: []sealcheck.ObservedChar{
			{Rune: 'a', Angle: 0, Tolerance: 0},
			{Rune: 'b', Angle: 30, Tolerance: 0},
			{Rune: sealcheck.Missing, Angle: 60, Tolerance: 0},
			{Rune: 'd', Angle: 90, Tolerance: 0},
			{Rune: 'e', Angle: 120, Tolerance: 0},
		},
	}
	arcB := sealcheck.Arc{
		ID:             "B",
		DirectionKnown: true,
		Forward:        true,
		Slots: []sealcheck.ObservedChar{
			{Rune: 'f', Angle: 150, Tolerance: 0},
			{Rune: 'g', Angle: 180, Tolerance: 0},
			{Rune: 'h', Angle: 210, Tolerance: 0},
			{Rune: 'i', Angle: 240, Tolerance: 0},
			{Rune: 'j', Angle: 270, Tolerance: 0},
			{Rune: 'k', Angle: 300, Tolerance: 0},
			{Rune: 'l', Angle: 330, Tolerance: 0},
		},
	}

	rep, err := sealcheck.Solve(tpl, []sealcheck.Arc{arcA, arcB})
	if err != nil {
		fmt.Println("error:", err)
		return
	}
	pr := rep.Pairs[0]
	fmt.Printf("pair %s|%s compatible=%v groupSolvable=%v disputed=%d\n",
		pr.ID1, pr.ID2, pr.Compatible, rep.GroupSolvable, len(rep.DisputedPairs))
	fmt.Printf("witness rotation=%.0f reversedA=%v reversedB=%v\n",
		pr.Feasible[0].Rotation, pr.Feasible[0].A.Reversed, pr.Feasible[0].B.Reversed)
	// Output:
	// pair A|B compatible=true groupSolvable=true disputed=0
	// witness rotation=0 reversedA=false reversedB=false
}
