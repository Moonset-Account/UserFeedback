package readahead_test

import (
	"fmt"
	"time"

	"readahead"
)

func ExampleSolve() {
	in := readahead.Input{
		Pages: map[readahead.PageID]readahead.PageLocation{
			"a": {Layer: "rootfs", Offset: 0},
			"b": {Layer: "rootfs", Offset: 2}, // offset 1 is a gap page
		},
		Trace: []readahead.TouchEvent{
			{Page: "a", ComputationGap: 11 * time.Millisecond},
			{Page: "b"},
		},
		Config: readahead.Config{
			FixedLatency:     10 * time.Millisecond,
			PerPageLatency:   1 * time.Millisecond,
			MaxResidentPages: 4,
		},
	}

	plan, err := readahead.Solve(in)
	if err != nil {
		panic(err)
	}

	fmt.Println("total blocking:", plan.TotalBlocking)
	for _, w := range plan.Waits {
		fmt.Printf("event %d page %s wait [%v, %v] (%v)\n",
			w.EventIndex, w.Page, w.Start, w.End, w.Duration)
	}
	for _, r := range plan.Reads {
		fmt.Printf("read #%d %s pages [%d,%d] at [%v,%v] kind=%s\n",
			r.Sequence, r.Layer, r.StartOffset, r.EndOffset, r.Start, r.End, r.Kind)
	}

	// Output:
	// total blocking: 11ms
	// event 0 page a wait [0s, 11ms] (11ms)
	// read #1 rootfs pages [0,0] at [0s,11ms] kind=on-demand
	// read #2 rootfs pages [2,2] at [11ms,22ms] kind=read-ahead
}
