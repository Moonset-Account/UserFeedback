// Command demo runs a small synthetic two-station planning scenario through
// the framesched library and prints the shortest feasible cyclic plan.
//
// It is an offline, self-contained example: no network access and no
// external data. Run with:
//
//	go run ./cmd/demo
package main

import (
	"fmt"

	"framesched"
)

func main() {
	// Two adjacent base stations A and B.
	//   - A is anchored: its synchronization slot 0 must be Uplink.
	//   - A has no direction-change guard.
	//   - B needs one silent guard slot at every U<->D change (cyclic).
	//   - The adjacency edge forbids opposite directions in the same slot.
	p := framesched.Problem{
		Stations: []framesched.StationSpec{
			{
				ID: "A", MinUplink: 1, MinDownlink: 1,
				GuardSlots: 0, MaxServiceGap: 8,
				Anchor: &framesched.Anchor{StationID: "A", Slot: 0, Dir: framesched.Uplink},
			},
			{
				ID: "B", MinUplink: 1, MinDownlink: 1,
				GuardSlots: 1, MaxServiceGap: 6,
			},
		},
		Edges:       []framesched.Edge{{A: "A", B: "B"}},
		MaxFrameLen: 8,
	}

	sol, err := framesched.Solve(p)
	if err != nil {
		fmt.Printf("no feasible plan: %v\n", err)
		return
	}
	if err := framesched.VerifySolution(p, sol); err != nil {
		fmt.Printf("internal verification failed: %v\n", err)
		return
	}

	fmt.Println("Synthetic adjacent-station TDD frame planning")
	fmt.Println("Constraints: edge A-B forbids U/D opposition; B guard=1; A anchor slot0=U")
	fmt.Println()
	fmt.Println(sol.String())
	fmt.Printf("\nLengths searched: %v (shortest = %d)\n", sol.LengthsTried, sol.FrameLen)
}
