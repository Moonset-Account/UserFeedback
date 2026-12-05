package overloadwatch

import (
	"fmt"
	"math"
)

// maxTicks bounds the horizon of a single combination simulation. The alarm
// necessarily happens at or before the last aggregation beat that can still
// observe a post-event held value, so this bound is comfortably generous.
const maxTicks = int64(math.MaxInt32)

// state holds the mutable per-combination simulation state.
type state struct {
	held   []int // current held value per probe
	hitRun int
}

// simulate walks one combination tick by tick and returns either the alarm
// tick (notify=true) or notify=false once the horizon is exhausted.
//
// If trace is non-nil, one record per simulated tick is appended to it.
func simulate(cfg Config, phases []int64, start int64, trace *[]TickRecord) (notified bool, tick int64) {
	n := len(cfg.Probes)
	st := state{held: make([]int, n)}
	end := start + cfg.Duration - 1
	limit := horizon(cfg, start)

	for t := int64(0); t <= limit; t++ {
		active := t >= start && t <= end

		rec := TickRecord{Tick: t, EventActive: active}
		if trace != nil {
			rec.Probes = make([]ProbeSample, n)
		}

		// Sample phase. A scheduled, non-missed sample always overwrites the
		// held value with the current report (1 inside the window, 0 outside).
		// A missed sample leaves the previously held value untouched.
		for i := range cfg.Probes {
			p := &cfg.Probes[i]
			scheduled := scheduledAt(t, phases[i], p.Period)
			missed := scheduled && isMissed(p, t)
			sampledNow := scheduled && !missed
			if sampledNow {
				if active {
					st.held[i] = 1
				} else {
					st.held[i] = 0
				}
			}
			if trace != nil {
				rec.Probes[i] = ProbeSample{
					Name:      p.Name,
					Scheduled: scheduled,
					Sampled:   sampledNow,
					Missed:    missed,
					Value:     st.held[i],
				}
			}
		}

		// Aggregate phase, strictly after the sample phase of the same tick.
		aggregated := t >= cfg.AggPhase && (t-cfg.AggPhase)%cfg.AggPeriod == 0
		if aggregated {
			rec.Aggregated = true
			hits := 0
			for i := range st.held {
				if st.held[i] >= cfg.Threshold {
					hits++
				}
			}
			rec.HitCount = hits
			if hits >= cfg.RequiredProbes {
				st.hitRun++
			} else {
				st.hitRun = 0
			}
			rec.Run = st.hitRun
			if st.hitRun >= cfg.ConsecutiveBeats {
				rec.Alarm = true
				if trace != nil {
					*trace = append(*trace, rec)
				}
				return true, t
			}
		}

		if trace != nil {
			*trace = append(*trace, rec)
		}
	}
	return false, 0
}

// scheduledAt reports whether tick t is a sample tick for phase ph and period
// per. Sampling starts at the phase itself (first sample at t == ph).
func scheduledAt(t, ph, per int64) bool {
	if t < ph {
		return false
	}
	return (t-ph)%per == 0
}

// isMissed reports whether tick t is listed in p.Misses.
func isMissed(p *Probe, t int64) bool {
	for _, m := range p.Misses {
		if m == t {
			return true
		}
	}
	return false
}

// horizon returns the last tick worth simulating for a given start.
//
// A probe's held value can be 1 only on ticks at or before the last sample
// that observed the window. Without misses that sample is the last scheduled
// tick <= end, and the value is cleared at the following sample, at most one
// period later. A missed sample defers clearing by one more period, and the
// worst deferral chain is bounded by the number of listed missed ticks, so
// end + (len(Misses)+1)*Period is a safe per-probe clearing bound. We take the
// maximum over probes and add aggregator slack so the final hit run can finish.
//
// The bound is a safety net, not a truncation: if it would exceed maxTicks the
// scenario is rejected during validation, so simulate always sees a bound that
// truly covers every possible alarm.
func horizon(cfg Config, start int64) int64 {
	end := start + cfg.Duration - 1
	last := end
	for i := range cfg.Probes {
		p := &cfg.Probes[i]
		cand := end + int64(len(p.Misses)+1)*p.Period
		if cand > last {
			last = cand
		}
	}
	return last + cfg.AggPeriod*int64(cfg.ConsecutiveBeats) + 1
}

// String renders a one-line summary of the scenario.
func (cfg Config) String() string {
	return fmt.Sprintf("overloadwatch: %d probes, agg period %d phase %d, required %d, beats %d, window [%d,%d]+%d",
		len(cfg.Probes), cfg.AggPeriod, cfg.AggPhase, cfg.RequiredProbes,
		cfg.ConsecutiveBeats, cfg.StartMin, cfg.StartMax, cfg.Duration)
}
