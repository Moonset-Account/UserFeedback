// Command demo runs two local synthetic scenarios through the
// offlinecorrection module and prints the corrected histogram trace. It uses
// only in-memory data and the Go standard library; it performs no network or
// filesystem access.
//
// Run from the module root:
//
//	go run ./cmd/demo
package main

import (
	"fmt"
	"io"
	"os"
	"time"

	"offlinecorrection"
)

func main() {
	run(os.Stdout)
}

// run executes the synthetic demonstrations and writes the report to w. It is
// split out from main so the demo output can be asserted by tests.
func run(w io.Writer) {
	base := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)

	fmt.Fprintln(w, "== scenario 1: one stuck request blocks four planned slots ==")
	runCanonical(w, base)

	fmt.Fprintln(w)
	fmt.Fprintln(w, "== scenario 2: long stall spanning two 10s windows ==")
	runTwoWindowStall(w, base)
}

func runCanonical(w io.Writer, base time.Time) {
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
	printResult(w, base, res)
}

func runTwoWindowStall(w io.Writer, base time.Time) {
	in := offlinecorrection.Input{
		Config: offlinecorrection.Config{
			WindowSize: 10 * time.Second,
			WindowBase: base,
			Horizon:    base.Add(20 * time.Second),
		},
		Schedules: []offlinecorrection.ClientSchedule{{
			ClientID: "client-2",
			Origin:   base,
			Segments: []offlinecorrection.IntervalSegment{{Start: 0, Interval: time.Second}},
		}},
		Requests: []offlinecorrection.Request{
			// Occupation [T+8, T+14) crosses the T+10 boundary: two windows.
			{ID: "long-block", ClientID: "client-2", Start: base.Add(8 * time.Second), End: base.Add(14 * time.Second)},
			{ID: "resume", ClientID: "client-2", Start: base.Add(14 * time.Second), End: base.Add(15 * time.Second)},
		},
	}
	res, err := offlinecorrection.Correct(in)
	if err != nil {
		panic(err)
	}
	printResult(w, base, res)
}

func printResult(w io.Writer, base time.Time, res *offlinecorrection.Result) {
	fmt.Fprintf(w, "stats: clients=%d ticks=%d measured=%d corrections=%d pauseSuppressed=%d\n",
		res.Stats.Clients, res.Stats.PlannedTicks, res.Stats.MeasuredSamples,
		res.Stats.CorrectionSamples, res.Stats.PauseSuppressedTicks)
	for _, win := range res.Windows {
		fmt.Fprintf(w, "window [%s, %s) index=%d total=%d measured=%d correction=%d sum=%s blockers=%v\n",
			formatTime(win.Start, base), formatTime(win.End, base), win.Index,
			win.Total, win.MeasuredCount, win.CorrectionCount, win.Sum, win.BlockingRequestIDs)
	}
	for _, c := range res.Corrections {
		fmt.Fprintf(w, "  correction %s: missed@%s delay=%s window=%d -> blocker %s unblock@%s\n",
			c.ID, formatTime(c.PlannedAt, base), c.Delay, c.WindowIndex,
			c.BlockingRequestID, formatTime(c.BlockingEnd, base))
	}
}

func formatTime(t, base time.Time) string {
	return fmt.Sprintf("T+%ds", int(t.Sub(base)/time.Second))
}
