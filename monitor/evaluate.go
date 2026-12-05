package overloadwatch

import (
	"errors"
	"fmt"
)

// Evaluate enumerates every configured phase combination crossed with every
// start in [StartMin, StartMax], simulates each, and returns the earliest and
// latest notification plus (when relevant) a fully reproducible example of a
// combination that is never detected.
//
// Enumeration order is deterministic: the probe's phase list is the outer
// nesting from probe 0 to probe n-1, and the start tick is the innermost
// varying axis. The first combination in that order wins every tie.
func Evaluate(cfg Config) (Result, error) {
	c, err := normConfig(cfg)
	if err != nil {
		return Result{}, err
	}

	var res Result

	// Materialise the per-probe phase lists once.
	lists := make([][]int64, len(c.Probes))
	for i := range c.Probes {
		lists[i] = c.Probes[i].phases()
	}

	phases := make([]int64, len(c.Probes))
	idx := make([]int, len(c.Probes))
	for i := range lists {
		phases[i] = lists[i][0]
	}

	for {
		for start := c.StartMin; start <= c.StartMax; start++ {
			notified, tick := simulate(c, phases, start, nil)
			res.CombosEvaluated++
			if notified {
				if !res.HasEarliest || tick < res.Earliest.Tick {
					res.HasEarliest = true
					res.Earliest = Alarm{Tick: tick, Phases: cloneInt64(phases), Start: start}
				}
				if !res.HasLatest || tick > res.Latest.Tick {
					res.HasLatest = true
					res.Latest = Alarm{Tick: tick, Phases: cloneInt64(phases), Start: start}
				}
			} else {
				res.MissCount++
				if !res.HasMiss {
					res.HasMiss = true
					res.SampleMiss = Alarm{Phases: cloneInt64(phases), Start: start}
					var trace []TickRecord
					_, _ = simulate(c, phases, start, &trace)
					res.Trace = trace
				}
			}
		}

		// Advance the odometer over the phase candidate lists.
		k := len(idx) - 1
		for ; k >= 0; k-- {
			idx[k]++
			if idx[k] < len(lists[k]) {
				phases[k] = lists[k][idx[k]]
				break
			}
			idx[k] = 0
			phases[k] = lists[k][0]
		}
		if k < 0 {
			break
		}
	}

	return res, nil
}

// SimulateCombo simulates one explicit combination and returns its full trace.
// It is the tool for reproducing a single phase assignment over a single
// event start tick, including any fully missed case reported by Evaluate.
func SimulateCombo(cfg Config, phases []int64, start int64) (ComboResult, error) {
	c, err := normConfig(cfg)
	if err != nil {
		return ComboResult{}, err
	}
	if err := checkCombo(c, phases, start); err != nil {
		return ComboResult{}, err
	}

	var trace []TickRecord
	notified, tick := simulate(c, phases, start, &trace)
	out := ComboResult{
		Phases: cloneInt64(phases),
		Start:  start,
		Trace:  trace,
	}
	if notified {
		out.Notified = true
		out.AlarmTick = tick
	}
	return out, nil
}

// checkCombo validates an explicit combination against a normalized config.
func checkCombo(c Config, phases []int64, start int64) error {
	if len(phases) != len(c.Probes) {
		return fmt.Errorf("%w: got %d phases for %d probes", ErrBadProbe, len(phases), len(c.Probes))
	}
	for i := range c.Probes {
		if phases[i] < 0 || phases[i] >= c.Probes[i].Period {
			return fmt.Errorf("%w: probe %q: phase %d outside [0,%d)",
				ErrBadProbe, c.Probes[i].Name, phases[i], c.Probes[i].Period)
		}
		if !containsInt64(c.Probes[i].phases(), phases[i]) {
			return fmt.Errorf("%w: probe %q: phase %d is not one of its candidates",
				ErrBadProbe, c.Probes[i].Name, phases[i])
		}
	}
	if start < c.StartMin || start > c.StartMax {
		return fmt.Errorf("%w: start %d outside [%d,%d]",
			ErrBadWindow, start, c.StartMin, c.StartMax)
	}
	return nil
}

// FirstMiss reproduces the first fully missed combination of a Result that
// reports HasMiss, returning its trace. It is a convenience wrapper over
// SampleMiss + SimulateCombo.
func FirstMiss(cfg Config, res Result) (ComboResult, error) {
	if !res.HasMiss {
		return ComboResult{}, ErrNoMiss
	}
	return SimulateCombo(cfg, res.SampleMiss.Phases, res.SampleMiss.Start)
}

// ErrNoMiss is returned by FirstMiss when no combination was missed.
var ErrNoMiss = errors.New("overloadwatch: result has no missed combination")

func containsInt64(xs []int64, v int64) bool {
	for _, x := range xs {
		if x == v {
			return true
		}
	}
	return false
}

func cloneInt64(xs []int64) []int64 {
	out := make([]int64, len(xs))
	copy(out, xs)
	return out
}
