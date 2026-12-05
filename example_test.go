package refmix_test

import (
	"fmt"

	"refmix"
)

// ExampleRender shows a two-path mix with an integer delay and a time
// segment permission; the output is exact int64 arithmetic.
func ExampleRender() {
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "mic", Samples: []int64{1, 2, 3, 4}}},
		Edges: []refmix.Edge{
			{From: "mic", To: "room", Coeff: 1, Delay: 0},
			{From: "mic", To: "room", Coeff: 2, Delay: 1},
		},
		Access: []refmix.Access{{
			DestinationID: "room",
			Grants: []refmix.Grant{{
				SourceID: "mic",
				Windows:  []refmix.Interval{{Start: 0, End: 8}},
			}},
		}},
		Length: 6,
	}
	tracks, err := refmix.Render(spec)
	if err != nil {
		panic(err)
	}
	fmt.Println(tracks["room"])
	// Output: [1 4 7 10 8 0]
}
