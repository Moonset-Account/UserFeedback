package offlinecorrection_test

import (
	"fmt"
	"time"

	"offlinecorrection"
)

// ExampleCorrect demonstrates the full offline correction flow on a small
// synthetic closed-loop scenario: one request blocks for 25s, missing four
// planned slots; the corrected histogram is returned with traceable records.
func ExampleCorrect() {
	base := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	in := offlinecorrection.Input{
		Config: offlinecorrection.Config{
			WindowSize:  10 * time.Second,
			WindowBase:  base,
			Horizon:     base.Add(40 * time.Second),
			LatencyBins: []time.Duration{5 * time.Second, 10 * time.Second, 20 * time.Second},
		},
		Schedules: []offlinecorrection.ClientSchedule{{
			ClientID: "client-1",
			Origin:   base,
			Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: 5 * time.Second}},
		}},
		Requests: []offlinecorrection.Request{
			{ID: "block-1", ClientID: "client-1", Start: base, End: base.Add(25 * time.Second)},
			{ID: "ok-2", ClientID: "client-1", Start: base.Add(30 * time.Second), End: base.Add(31 * time.Second)},
		},
	}

	res, err := offlinecorrection.Correct(in)
	if err != nil {
		panic(err)
	}
	fmt.Printf("measured=%d corrections=%d windows=%d\n",
		res.Stats.MeasuredSamples, res.Stats.CorrectionSamples, len(res.Windows))
	for _, c := range res.Corrections {
		missedAt := int(c.PlannedAt.Sub(base) / time.Second)
		delay := int(c.Delay / time.Second)
		fmt.Printf("missed@%ds delay=%ds window=%d blocker=%s\n",
			missedAt, delay, c.WindowIndex, c.BlockingRequestID)
	}
	// Output:
	// measured=2 corrections=4 windows=4
	// missed@5s delay=20s window=0 blocker=block-1
	// missed@10s delay=15s window=1 blocker=block-1
	// missed@15s delay=10s window=1 blocker=block-1
	// missed@20s delay=5s window=2 blocker=block-1
}
