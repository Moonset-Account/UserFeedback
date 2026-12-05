package main

import (
	"fmt"
	"io"

	ow "overloadwatch/monitor"
)

// DemoConfig is the fixed synthetic scenario shown by the demo command.
// Two probes sample on different integer periods with shortlisted phases; the
// cpu probe additionally misses one scheduled sample that can protect a stale
// overload value.
func DemoConfig() ow.Config {
	return ow.Config{
		Probes: []ow.Probe{
			{Name: "cpu", Period: 4, Phases: []int64{0, 1, 2}, Misses: []int64{8}},
			{Name: "mem", Period: 6, Phases: []int64{0, 2, 4}},
		},
		AggPeriod:        2,
		AggPhase:         1,
		RequiredProbes:   2,
		ConsecutiveBeats: 2,
		Threshold:        1,
		StartMin:         0,
		StartMax:         9,
		Duration:         5,
	}
}

// Run evaluates DemoConfig and writes a human-readable report to w.
func Run(w io.Writer, cfg ow.Config) error {
	res, err := ow.Evaluate(cfg)
	if err != nil {
		return err
	}

	fmt.Fprintf(w, "scenario: %s\n", cfg)
	fmt.Fprintf(w, "combinations evaluated: %d\n", res.CombosEvaluated)
	if res.HasEarliest {
		fmt.Fprintf(w, "earliest notification: tick %d  phases=%v start=%d\n",
			res.Earliest.Tick, res.Earliest.Phases, res.Earliest.Start)
		fmt.Fprintf(w, "latest notification:   tick %d  phases=%v start=%d\n",
			res.Latest.Tick, res.Latest.Phases, res.Latest.Start)
	} else {
		fmt.Fprintln(w, "no combination ever notifies")
	}

	if res.HasMiss {
		fmt.Fprintf(w, "fully missed combinations: %d (first: phases=%v start=%d)\n",
			res.MissCount, res.SampleMiss.Phases, res.SampleMiss.Start)
		fmt.Fprintln(w, "tick-by-tick reproduction of the first miss:")
		printTrace(w, res.Trace)
	} else {
		fmt.Fprintln(w, "every combination notifies at least once")
	}
	return nil
}

func printTrace(w io.Writer, tr []ow.TickRecord) {
	for _, r := range tr {
		fmt.Fprintf(w, "  t=%2d active=%-5v", r.Tick, r.EventActive)
		for _, p := range r.Probes {
			state := "hold"
			switch {
			case p.Sampled:
				state = "sample"
			case p.Missed:
				state = "MISSED"
			}
			fmt.Fprintf(w, " %s=%d(%s)", p.Name, p.Value, state)
		}
		if r.Aggregated {
			fmt.Fprintf(w, " | beat hits=%d run=%d", r.HitCount, r.Run)
		}
		if r.Alarm {
			fmt.Fprint(w, " | ALARM")
		}
		fmt.Fprintln(w)
	}
}
