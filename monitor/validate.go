package overloadwatch

import (
	"errors"
	"fmt"
)

var (
	// ErrNoProbes is returned when Config.Probes is empty.
	ErrNoProbes = errors.New("overloadwatch: config has no probes")
	// ErrBadProbe is for per-probe field violations (period, phase, negative
	// miss, duplicate names).
	ErrBadProbe = errors.New("overloadwatch: invalid probe")
	// ErrBadAggregator is for aggregator period/phase/required/beats violations.
	ErrBadAggregator = errors.New("overloadwatch: invalid aggregator")
	// ErrBadWindow is for invalid start range or duration.
	ErrBadWindow = errors.New("overloadwatch: invalid overload window")
	// ErrTooManyCombinations is returned when the phase/start cartesian
	// product exceeds the configured cap.
	ErrTooManyCombinations = errors.New("overloadwatch: too many combinations")
	// ErrTooExpensive is returned when the total simulated work (combinations
	// times the per-combination tick horizon) exceeds the work budget.
	ErrTooExpensive = errors.New("overloadwatch: scenario exceeds the work budget")
)

// phaseResidueAllowed reports whether r is an allowed candidate phase.
func phaseResidueAllowed(p *Probe, r int64) bool {
	for _, ph := range p.phases() {
		if ph == r {
			return true
		}
	}
	return false
}

// phases returns the candidate phases for a probe, defaulting to every
// residue when the probe does not list any.
func (p Probe) phases() []int64 {
	if len(p.Phases) == 0 {
		out := make([]int64, p.Period)
		for i := range out {
			out[i] = int64(i)
		}
		return out
	}
	return p.Phases
}

// normConfig applies defaults and validates the whole configuration. It
// returns a normalized copy so callers may keep using their own value.
func normConfig(cfg Config) (Config, error) {
	out := cfg
	if out.Threshold == 0 {
		out.Threshold = 1
	}
	if out.MaxCombinations <= 0 {
		out.MaxCombinations = DefaultMaxCombinations
	}

	if out.AggPeriod < 1 {
		return out, fmt.Errorf("%w: AggPeriod must be >= 1, got %d", ErrBadAggregator, out.AggPeriod)
	}
	if out.AggPhase < 0 || out.AggPhase >= out.AggPeriod {
		return out, fmt.Errorf("%w: AggPhase must be in [0,%d), got %d", ErrBadAggregator, out.AggPeriod, out.AggPhase)
	}
	if out.RequiredProbes < 1 {
		return out, fmt.Errorf("%w: RequiredProbes must be >= 1, got %d", ErrBadAggregator, out.RequiredProbes)
	}
	if out.ConsecutiveBeats < 1 {
		return out, fmt.Errorf("%w: ConsecutiveBeats must be >= 1, got %d", ErrBadAggregator, out.ConsecutiveBeats)
	}

	if len(out.Probes) == 0 {
		return out, ErrNoProbes
	}
	if out.RequiredProbes > len(out.Probes) {
		return out, fmt.Errorf(
			"%w: RequiredProbes %d exceeds probe count %d: no beat can ever hit",
			ErrBadAggregator, out.RequiredProbes, len(out.Probes))
	}
	seen := make(map[string]bool, len(out.Probes))
	for i := range out.Probes {
		p := &out.Probes[i]
		if p.Period < 1 {
			return out, fmt.Errorf("%w: probe %d (%q): Period must be >= 1, got %d",
				ErrBadProbe, i, p.Name, p.Period)
		}
		if seen[p.Name] {
			return out, fmt.Errorf("%w: probe %d: duplicate name %q", ErrBadProbe, i, p.Name)
		}
		seen[p.Name] = true
		for _, ph := range p.Phases {
			if ph < 0 || ph >= p.Period {
				return out, fmt.Errorf("%w: probe %q: phase %d outside [0,%d)",
					ErrBadProbe, p.Name, ph, p.Period)
			}
		}
		for _, m := range p.Misses {
			if m < 0 {
				return out, fmt.Errorf("%w: probe %q: missed tick %d is negative",
					ErrBadProbe, p.Name, m)
			}
		}
	}

	if out.Duration < 1 {
		return out, fmt.Errorf("%w: Duration must be >= 1, got %d", ErrBadWindow, out.Duration)
	}
	if out.Duration > maxTicks/2 {
		return out, fmt.Errorf("%w: Duration %d is unreasonably large", ErrBadWindow, out.Duration)
	}
	if out.StartMin < 0 {
		return out, fmt.Errorf("%w: StartMin must be >= 0, got %d", ErrBadWindow, out.StartMin)
	}
	if out.StartMax > maxTicks/2 {
		return out, fmt.Errorf("%w: StartMax %d is unreasonably large", ErrBadWindow, out.StartMax)
	}
	if out.StartMax < out.StartMin {
		return out, fmt.Errorf("%w: StartMax %d < StartMin %d", ErrBadWindow, out.StartMax, out.StartMin)
	}

	starts := out.StartMax - out.StartMin + 1
	if starts > int64(out.MaxCombinations) {
		return out, fmt.Errorf("%w: %d starts exceed cap of %d",
			ErrTooManyCombinations, starts, out.MaxCombinations)
	}

	n := int64(1)
	for i := range out.Probes {
		p := &out.Probes[i]
		// Guard the horizon arithmetic before it can overflow: end plus
		// (len(Misses)+1)*Period must stay small.
		if int64(len(p.Misses)+1) > maxTicks/p.Period {
			return out, fmt.Errorf("%w: probe %q: misses*period overflows the tick bound",
				ErrBadProbe, p.Name)
		}
		ph := int64(len(p.phases()))
		if ph > int64(out.MaxCombinations) || n > int64(out.MaxCombinations)/ph {
			return out, fmt.Errorf("%w: exceeds cap of %d", ErrTooManyCombinations, out.MaxCombinations)
		}
		n *= ph
	}
	if n > int64(out.MaxCombinations)/starts {
		return out, fmt.Errorf("%w: exceeds cap of %d", ErrTooManyCombinations, out.MaxCombinations)
	}

	// Reject scenarios whose per-combination simulation would be unrunnable or
	// could overflow the tick counter. Checked against the last start, which
	// yields the largest horizon.
	h := horizon(out, out.StartMax)
	if h > maxTicks {
		return out, fmt.Errorf("%w: simulation horizon %d exceeds limit %d",
			ErrBadWindow, h, maxTicks)
	}

	// Bound the aggregate work so a valid-looking config cannot hang the
	// process: combinations times horizon must fit the budget.
	combos := n * starts
	if combos > MaxWorkTicks/h {
		return out, fmt.Errorf("%w: %d combinations x %d ticks exceeds budget %d",
			ErrTooExpensive, combos, h, MaxWorkTicks)
	}

	return out, nil
}
