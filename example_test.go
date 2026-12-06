package framesched_test

import (
	"fmt"
	"strings"

	"framesched"
)

// ExampleSolve demonstrates the public API on the same synthetic adjacent
// stations scenario used by TestAdjacencyAndInterleaving. The Output block
// is asserted by `go test`, so the printed plan is execution-verified.
func ExampleSolve() {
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
		fmt.Println("error:", err)
		return
	}

	fmt.Printf("shortest L=%d tried=%v\n", sol.FrameLen, sol.LengthsTried)
	for _, ss := range sol.Stations {
		letters := make([]string, len(ss.Dir))
		for i, d := range ss.Dir {
			letters[i] = d.String()
		}
		fmt.Printf("%s: %s gap=%d idleRun=%d U=%d D=%d\n",
			ss.ID, strings.Join(letters, ""), ss.MaxServiceGap, ss.MaxIdleRun,
			ss.CountUplink, ss.CountDownlink)
	}
	// Output:
	// shortest L=4 tried=[4]
	// A: UUUD gap=1 idleRun=0 U=3 D=1
	// B: IUID gap=2 idleRun=1 U=1 D=1
}
