package overloadwatch

import (
	"errors"
	"testing"
)

func probes(names []string, period int64) []Probe {
	out := make([]Probe, len(names))
	for i, n := range names {
		out[i] = Probe{Name: n, Period: period}
	}
	return out
}

// TestSingleProbeFirstBeat sanity-checks the trivial chain: one probe, one
// required probe, one beat. Phase 0 of period 3 samples at t=0 while the
// window is active, and the aggregator reads at t=0 after the sample.
func TestSingleProbeFirstBeat(t *testing.T) {
	cfg := Config{
		Probes:           []Probe{{Name: "only", Period: 3, Phases: []int64{0, 1, 2}}},
		AggPeriod:        2,
		AggPhase:         0,
		RequiredProbes:   1,
		ConsecutiveBeats: 1,
		StartMin:         0,
		StartMax:         0,
		Duration:         2,
	}
	res, err := Evaluate(cfg)
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if !res.HasEarliest || !res.HasLatest {
		t.Fatalf("expected notifications, got %+v", res)
	}
	if res.Earliest.Tick != 0 {
		t.Fatalf("earliest = %d, want 0 (phase 0 samples at t=0)", res.Earliest.Tick)
	}
	// Phase 2 first samples at t=2, but the window is [0,1]; no beat can see
	// a 1 at all, so phase 2 must be a complete miss.
	if res.MissCount != 1 {
		t.Fatalf("miss count = %d, want exactly the phase-2 combination", res.MissCount)
	}
	if res.Latest.Tick != 2 || res.Latest.Phases[0] != 1 {
		t.Fatalf("latest = %+v, want phase 1 at tick 2", res.Latest)
	}
}

// TestPhaseSensitivity pins the spread between earliest and latest when the
// only variable is the probe phase.
func TestPhaseSensitivity(t *testing.T) {
	cfg := Config{
		Probes:           []Probe{{Name: "p", Period: 4, Phases: []int64{0, 1, 2, 3}}},
		AggPeriod:        1,
		AggPhase:         0,
		RequiredProbes:   1,
		ConsecutiveBeats: 1,
		StartMin:         0,
		StartMax:         0,
		Duration:         4, // active t=0..3 so every phase samples inside
	}
	res, err := Evaluate(cfg)
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if res.Earliest.Tick != 0 || res.Earliest.Phases[0] != 0 {
		t.Fatalf("earliest = %+v, want tick 0 / phase 0", res.Earliest)
	}
	if res.Latest.Tick != 3 || res.Latest.Phases[0] != 3 {
		t.Fatalf("latest = %+v, want tick 3 / phase 3", res.Latest)
	}
	if res.MissCount != 0 {
		t.Fatalf("every phase samples inside a 4-tick window at start 0, miss=%d", res.MissCount)
	}
}

// TestFullMiss is the canonical total miss: period-10 probe whose only
// candidate phase is 9, one-tick overload at t=0, aggregator reading on every
// tick. The probe never samples while the event is active.
func TestFullMiss(t *testing.T) {
	cfg := Config{
		Probes:           []Probe{{Name: "slow", Period: 10, Phases: []int64{9}}},
		AggPeriod:        1,
		AggPhase:         0,
		RequiredProbes:   1,
		ConsecutiveBeats: 1,
		StartMin:         0,
		StartMax:         0,
		Duration:         1,
	}
	res, err := Evaluate(cfg)
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if res.HasEarliest || res.HasLatest {
		t.Fatalf("expected total miss, got earliest=%+v latest=%+v", res.Earliest, res.Latest)
	}
	if !res.HasMiss || res.MissCount != 1 || res.CombosEvaluated != 1 {
		t.Fatalf("HasMiss=%v MissCount=%d combos=%d, want true/1/1",
			res.HasMiss, res.MissCount, res.CombosEvaluated)
	}

	// The reported miss must reproduce identically by hand.
	rep, err := SimulateCombo(cfg, res.SampleMiss.Phases, res.SampleMiss.Start)
	if err != nil {
		t.Fatalf("SimulateCombo: %v", err)
	}
	if rep.Notified {
		t.Fatalf("replayed miss notified at %d", rep.AlarmTick)
	}
	if err := tracesEqual(res.Trace, rep.Trace); err != nil {
		t.Fatalf("stored trace != direct trace: %v", err)
	}
	for _, r := range repoAggregated(rep.Trace) {
		if r.HitCount != 0 {
			t.Fatalf("tick %d hit=%d in a total miss", r.Tick, r.HitCount)
		}
		if r.Alarm {
			t.Fatalf("tick %d alarmed in a total miss", r.Tick)
		}
	}
	// Spot-check the trace at the scheduled sample tick: t=9 is scheduled but
	// the window closed at t=0, so the sample must read 0.
	for _, r := range rep.Trace {
		if r.Tick == 9 {
			ps := r.Probes[0]
			if !ps.Scheduled || !ps.Sampled || ps.Value != 0 {
				t.Fatalf("tick 9: %+v, want scheduled+sampled with value 0", ps)
			}
		}
	}
}

// TestMissSustainsStaleOverloadValue checks the "hold old value" clause: a
// probe samples 1 near the end of the window, and its clearing sample is
// suppressed, so the aggregator keeps reading 1 after the event ended.
func TestMissSustainsStaleOverloadValue(t *testing.T) {
	cfg := Config{
		Probes: []Probe{{
			Name:   "stale",
			Period: 4,
			Phases: []int64{0},
			Misses: []int64{4}, // would have cleared the 1 at t=4
		}},
		AggPeriod:        4,
		AggPhase:         1,
		RequiredProbes:   1,
		ConsecutiveBeats: 2,
		StartMin:         0,
		StartMax:         0,
		Duration:         2, // active at t=0,1; sample at t=0 sets 1
	}
	res, err := Evaluate(cfg)
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if !res.HasEarliest {
		t.Fatal("expected notification")
	}
	rep, err := SimulateCombo(cfg, []int64{0}, 0)
	if err != nil {
		t.Fatalf("SimulateCombo: %v", err)
	}
	// Beats at t=1 and t=5. Sample at 0 -> 1. The clearing sample at t=4 is
	// missed, so the value is still 1 at beat t=5 and the 2-run completes
	// there: the alarm lands *after* the event end (t=1).
	if !rep.Notified || rep.AlarmTick != 5 {
		t.Fatalf("alarm = %v/%d, want notified at 5", rep.Notified, rep.AlarmTick)
	}
	eventEnd := lastActive(rep.Trace)
	if eventEnd != 1 {
		t.Fatalf("event end = %d, want 1", eventEnd)
	}
	if rep.AlarmTick <= eventEnd {
		t.Fatalf("alarm %d should be after event end %d", rep.AlarmTick, eventEnd)
	}
	// Prove the miss is what bought the extra beat: the same config without
	// the miss sample clears at t=4 and can never complete a 2-beat run at 5.
	clean := cfg
	clean.Probes = []Probe{{Name: "stale", Period: 4, Phases: []int64{0}}}
	cleanRes, err := SimulateCombo(clean, []int64{0}, 0)
	if err != nil {
		t.Fatalf("SimulateCombo clean: %v", err)
	}
	if cleanRes.Notified {
		t.Fatalf("without the miss the alarm should not fire, got tick %d", cleanRes.AlarmTick)
	}
}

// TestMissCausesTotalMiss shows the opposite direction: a miss can erase the
// only sample that would have caught the event.
func TestMissCausesTotalMiss(t *testing.T) {
	cfg := Config{
		Probes: []Probe{{
			Name:   "victim",
			Period: 5,
			Phases: []int64{0},
			Misses: []int64{0},
		}},
		AggPeriod:        1,
		AggPhase:         0,
		RequiredProbes:   1,
		ConsecutiveBeats: 1,
		StartMin:         0,
		StartMax:         0,
		Duration:         1,
	}
	res, err := Evaluate(cfg)
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if !res.HasMiss || res.HasEarliest {
		t.Fatalf("expected total miss, got %+v", res)
	}
	rep, err := SimulateCombo(cfg, []int64{0}, 0)
	if err != nil {
		t.Fatalf("SimulateCombo: %v", err)
	}
	if rep.Trace[0].Probes[0].Sampled || !rep.Trace[0].Probes[0].Missed {
		t.Fatalf("tick 0: %+v, want a missed, unsampled tick", rep.Trace[0].Probes[0])
	}
	// Same config with the miss removed must notify at t=0.
	clean := cfg
	clean.Probes = []Probe{{Name: "victim", Period: 5, Phases: []int64{0}}}
	cleanRes, err := SimulateCombo(clean, []int64{0}, 0)
	if err != nil {
		t.Fatalf("SimulateCombo clean: %v", err)
	}
	if !cleanRes.Notified || cleanRes.AlarmTick != 0 {
		t.Fatalf("unmisted probe should alarm at 0, got %v/%d", cleanRes.Notified, cleanRes.AlarmTick)
	}
}

// TestConsecutiveBeatsRequiredAndReset: two probes, threshold on both, three
// consecutive beats required. The earliest alarm must be the third hitting
// beat, and a single non-hitting beat in the middle must push it later.
func TestConsecutiveBeatsRequiredAndReset(t *testing.T) {
	cfg := Config{
		Probes: []Probe{
			{Name: "a", Period: 1, Phases: []int64{0}},
			{Name: "b", Period: 4, Phases: []int64{0, 1, 2, 3}},
		},
		AggPeriod:        1,
		AggPhase:         0,
		RequiredProbes:   2,
		ConsecutiveBeats: 3,
		StartMin:         0,
		StartMax:         0,
		Duration:         10,
	}
	res, err := Evaluate(cfg)
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if !res.HasEarliest {
		t.Fatal("expected notification")
	}
	// Probe a hits immediately at t=0. Probe b with phase 0 also samples at 0,
	// so beats 0,1,2 all hit and the alarm is at t=2.
	if res.Earliest.Tick != 2 {
		t.Fatalf("earliest = %d, want 2 (third consecutive hit)", res.Earliest.Tick)
	}
	// Phase 3 of b first samples at t=3: beats 0,1,2 see only probe a (hit
	// count 1 < 2), the run starts at t=3, so the alarm lands at t=5.
	if res.Latest.Phases[1] != 3 || res.Latest.Tick != 5 {
		t.Fatalf("latest = %+v, want phase 3 at tick 5", res.Latest)
	}
}

// TestRunResetsOnNonHittingBeat injects a miss that empties one beat and
// TestHoldSustainsExactBeatCount pins how many consecutive beats a single
// sampled overload can sustain, i.e. where the run must reset on clear.
func TestHoldSustainsExactBeatCount(t *testing.T) {
	cfg := Config{
		Probes:           []Probe{{Name: "a", Period: 4, Phases: []int64{0}}},
		AggPeriod:        1,
		AggPhase:         0,
		RequiredProbes:   1,
		ConsecutiveBeats: 3,
		StartMin:         0,
		StartMax:         0,
		Duration:         3, // active at 0,1,2; sample at t=0 sets 1
	}
	// The probe samples at 0,4,8. The t=0 sample sets 1 and it is held until
	// the t=4 sample clears it, so beats 0,1,2,3 see 1 and beat 4 resets.
	rep, err := SimulateCombo(cfg, []int64{0}, 0)
	if err != nil {
		t.Fatalf("SimulateCombo: %v", err)
	}
	if !rep.Notified || rep.AlarmTick != 2 {
		t.Fatalf("alarm = %v/%d, want notified at 2", rep.Notified, rep.AlarmTick)
	}

	// A 4-beat run still fits: beats 0,1,2,3 all hit off the same held 1, so
	// the alarm lands on the fourth hit at t=3.
	cfg.ConsecutiveBeats = 4
	four, err := SimulateCombo(cfg, []int64{0}, 0)
	if err != nil {
		t.Fatalf("SimulateCombo four-beat run: %v", err)
	}
	if !four.Notified || four.AlarmTick != 3 {
		t.Fatalf("4-beat run alarm = %v/%d, want notified at 3", four.Notified, four.AlarmTick)
	}

	// A 5-beat run exceeds the 4-beat hold and can never complete.
	cfg.ConsecutiveBeats = 5
	res, err := SimulateCombo(cfg, []int64{0}, 0)
	if err != nil {
		t.Fatalf("SimulateCombo long run: %v", err)
	}
	if res.Notified {
		t.Fatalf("5-beat run from a 4-beat hold should miss, got tick %d", res.AlarmTick)
	}
}

// TestValidation rejects malformed scenarios so callers get loud failures.
func TestValidation(t *testing.T) {
	good := Config{
		Probes:           []Probe{{Name: "x", Period: 2}},
		AggPeriod:        2,
		AggPhase:         0,
		RequiredProbes:   1,
		ConsecutiveBeats: 1,
		StartMin:         0,
		StartMax:         0,
		Duration:         1,
	}
	cases := []struct {
		name string
		mut  func(*Config)
		want error
	}{
		{"no probes", func(c *Config) { c.Probes = nil }, ErrNoProbes},
		{"zero period", func(c *Config) { c.Probes[0].Period = 0 }, ErrBadProbe},
		{"bad phase", func(c *Config) { c.Probes[0].Phases = []int64{5} }, ErrBadProbe},
		{"duplicate name", func(c *Config) {
			c.Probes = append(c.Probes, Probe{Name: "x", Period: 2})
		}, ErrBadProbe},
		{"negative miss", func(c *Config) { c.Probes[0].Misses = []int64{-1} }, ErrBadProbe},
		{"miss outside candidate residues is inert", func(c *Config) {
			// Residue 1 is not a candidate phase of period 2, so this miss never
			// fires; the config stays valid and simply ignores the entry.
			c.Probes[0].Phases = []int64{0}
			c.Probes[0].Misses = []int64{1}
		}, nil},
		{"zero agg period", func(c *Config) { c.AggPeriod = 0 }, ErrBadAggregator},
		{"agg phase out of range", func(c *Config) { c.AggPhase = 2 }, ErrBadAggregator},
		{"required exceeds probes", func(c *Config) { c.RequiredProbes = 2 }, ErrBadAggregator},
		{"zero beats", func(c *Config) { c.ConsecutiveBeats = 0 }, ErrBadAggregator},
		{"zero duration", func(c *Config) { c.Duration = 0 }, ErrBadWindow},
		{"negative start", func(c *Config) { c.StartMin = -1 }, ErrBadWindow},
		{"start max below min", func(c *Config) {
			c.StartMin, c.StartMax = 3, 2
		}, ErrBadWindow},
		{"too many combinations", func(c *Config) { c.MaxCombinations = 1; c.StartMax = 1 }, ErrTooManyCombinations},
		{"duration too large", func(c *Config) { c.Duration = maxTicks }, ErrBadWindow},
		{"start too large", func(c *Config) { c.StartMin, c.StartMax = maxTicks, maxTicks }, ErrBadWindow},
		{"work budget exceeded", func(c *Config) {
			// 100 starts x a horizon of ~1e9 ticks blows the 4e8 budget.
			c.Probes = []Probe{{Name: "big", Period: 100_000_000, Phases: []int64{0}}}
			c.StartMin, c.StartMax = 0, 99
			c.Duration = 1
		}, ErrTooExpensive},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			cfg := good
			// Deep-copy the slice so mutations do not leak between cases.
			cfg.Probes = append([]Probe(nil), good.Probes...)
			tc.mut(&cfg)
			if _, err := Evaluate(cfg); !errors.Is(err, tc.want) {
				t.Fatalf("err = %v, want %v", err, tc.want)
			}
		})
	}
}

// TestDeterministicTieBreak: two identical one-phase probes over two starts
// produce two combinations. Both notify on the same tick, so earliest must be
// the first enumeration entry (start 0) and latest the last (start 1).
func TestDeterministicTieBreak(t *testing.T) {
	cfg := Config{
		Probes: []Probe{
			{Name: "a", Period: 1, Phases: []int64{0}},
			{Name: "b", Period: 1, Phases: []int64{0}},
		},
		AggPeriod:        1,
		AggPhase:         0,
		RequiredProbes:   2,
		ConsecutiveBeats: 1,
		StartMin:         0,
		StartMax:         1,
		Duration:         3,
	}
	res, err := Evaluate(cfg)
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if res.CombosEvaluated != 2 {
		t.Fatalf("combos = %d, want 2", res.CombosEvaluated)
	}
	if res.Earliest.Start != 0 || res.Latest.Start != 1 {
		t.Fatalf("earliest start %d latest start %d, want 0/1", res.Earliest.Start, res.Latest.Start)
	}
}

// TestSimulateComboRejectsForeignCombination guards the explicit replay API.
func TestSimulateComboRejectsForeignCombination(t *testing.T) {
	cfg := Config{
		Probes:           []Probe{{Name: "p", Period: 4, Phases: []int64{0, 1}}},
		AggPeriod:        1,
		AggPhase:         0,
		RequiredProbes:   1,
		ConsecutiveBeats: 1,
		StartMin:         0,
		StartMax:         0,
		Duration:         1,
	}
	if _, err := SimulateCombo(cfg, []int64{2}, 0); !errors.Is(err, ErrBadProbe) {
		t.Fatalf("phase 2 not a candidate: err = %v", err)
	}
	if _, err := SimulateCombo(cfg, []int64{0}, 5); !errors.Is(err, ErrBadWindow) {
		t.Fatalf("start 5 outside range: err = %v", err)
	}
	if _, err := SimulateCombo(cfg, nil, 0); !errors.Is(err, ErrBadProbe) {
		t.Fatalf("arity mismatch: err = %v", err)
	}
}

// TestHorizonIsEnough proves the simulation horizon does not truncate a real
// alarm: a long chain of misses keeps the stale 1 alive far past the window.
func TestHorizonIsEnough(t *testing.T) {
	cfg := Config{
		Probes: []Probe{{
			Name:   "p",
			Period: 5,
			Phases: []int64{0},
			Misses: []int64{5, 10, 15, 20},
		}},
		AggPeriod:        1,
		AggPhase:         0,
		RequiredProbes:   1,
		ConsecutiveBeats: 12,
		StartMin:         0,
		StartMax:         0,
		Duration:         1,
	}
	rep, err := SimulateCombo(cfg, []int64{0}, 0)
	if err != nil {
		t.Fatalf("SimulateCombo: %v", err)
	}
	// Sample at 0 sets 1; misses at 5,10,15,20 hold it until the successful
	// sample at 25 clears it. Beats 0..24 all read 1 -> a 12-beat run completes
	// at t=11, well within the horizon.
	if !rep.Notified || rep.AlarmTick != 11 {
		t.Fatalf("alarm = %v/%d, want notified at 11", rep.Notified, rep.AlarmTick)
	}
	// And a longer run than the hold cannot be satisfied.
	cfg.ConsecutiveBeats = 40
	long, err := SimulateCombo(cfg, []int64{0}, 0)
	if err != nil {
		t.Fatalf("SimulateCombo long: %v", err)
	}
	if long.Notified {
		t.Fatalf("40-beat run from a 25-tick hold should miss, got %d", long.AlarmTick)
	}
}

// TestMultiProbeWithMisses combines independent misses across probes.
func TestMultiProbeWithMisses(t *testing.T) {
	cfg := Config{
		Probes: []Probe{
			{Name: "a", Period: 6, Phases: []int64{0, 1, 2}, Misses: []int64{12}},
			{Name: "b", Period: 5, Phases: []int64{0, 1}},
		},
		AggPeriod:        3,
		AggPhase:         1,
		RequiredProbes:   2,
		ConsecutiveBeats: 2,
		StartMin:         0,
		StartMax:         9,
		Duration:         4,
	}
	res, err := Evaluate(cfg)
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	if res.CombosEvaluated != 6*10 {
		t.Fatalf("combos = %d, want 6 phases x 10 starts = 60", res.CombosEvaluated)
	}
	if !res.HasEarliest {
		t.Fatal("expected at least one notification")
	}
	// Every reported extreme must reproduce to the same tick.
	for _, a := range []Alarm{res.Earliest, res.Latest} {
		rep, err := SimulateCombo(cfg, a.Phases, a.Start)
		if err != nil {
			t.Fatalf("replay %+v: %v", a, err)
		}
		if !rep.Notified || rep.AlarmTick != a.Tick {
			t.Fatalf("replay %+v gave %v/%d", a, rep.Notified, rep.AlarmTick)
		}
	}
	// And no missing combination is actually notified when replayed.
	if res.HasMiss {
		rep, err := FirstMiss(cfg, res)
		if err != nil {
			t.Fatalf("FirstMiss: %v", err)
		}
		if rep.Notified {
			t.Fatalf("replayed miss %+v notified at %d", res.SampleMiss, rep.AlarmTick)
		}
	}
}
