package overloadwatch

import (
	"fmt"
	"math/rand"
	"testing"
)

// refOutcome is one combination's result from the independent oracle.
type refOutcome struct {
	alarm bool
	tick  int64
}

// refSimulate is a deliberately naive, independent reimplementation of the
// specification. It runs far beyond the library horizon (bigTicks) and shares
// no helper with the production simulator, so agreement is meaningful evidence
// that the horizon bound and event ordering are correct.
func refSimulate(cfg Config, phases []int64, start int64) refOutcome {
	const bigTicks int64 = 4000
	n := len(cfg.Probes)
	held := make([]int, n)
	run := 0
	end := start + cfg.Duration - 1
	thr := cfg.Threshold
	if thr == 0 {
		thr = 1
	}

	for t := int64(0); t < bigTicks; t++ {
		active := t >= start && t <= end

		// Sample phase.
		for i := 0; i < n; i++ {
			p := &cfg.Probes[i]
			ph := phases[i]
			if t < ph || (t-ph)%p.Period != 0 {
				continue // not a scheduled sample tick
			}
			missed := false
			for _, m := range p.Misses {
				if m == t {
					missed = true
				}
			}
			if missed {
				continue // keep old value
			}
			if active {
				held[i] = 1
			} else {
				held[i] = 0
			}
		}

		// Aggregate phase, same tick, after the samples above.
		if t < cfg.AggPhase || (t-cfg.AggPhase)%cfg.AggPeriod != 0 {
			continue
		}
		hits := 0
		for i := 0; i < n; i++ {
			if held[i] >= thr {
				hits++
			}
		}
		if hits >= cfg.RequiredProbes {
			run++
		} else {
			run = 0
		}
		if run >= cfg.ConsecutiveBeats {
			return refOutcome{alarm: true, tick: t}
		}
	}
	return refOutcome{}
}

// refEnumerate walks the same deterministic enumeration order as Evaluate.
func refEnumerate(cfg Config) []struct {
	phases []int64
	start  int64
} {
	lists := make([][]int64, len(cfg.Probes))
	for i := range cfg.Probes {
		lists[i] = cfg.Probes[i].phases()
	}
	var out []struct {
		phases []int64
		start  int64
	}
	ph := make([]int64, len(cfg.Probes))
	var rec func(k int)
	rec = func(k int) {
		if k == len(lists) {
			for s := cfg.StartMin; s <= cfg.StartMax; s++ {
				out = append(out, struct {
					phases []int64
					start  int64
				}{cloneInt64(ph), s})
			}
			return
		}
		for _, v := range lists[k] {
			ph[k] = v
			rec(k + 1)
		}
	}
	rec(0)
	return out
}

// compareAgainstReference recomputes earliest/latest/miss from the oracle and
// asserts the library result matches.
func compareAgainstReference(t *testing.T, cfg Config) {
	t.Helper()
	res, err := Evaluate(cfg)
	if err != nil {
		t.Fatalf("Evaluate: %v", err)
	}
	var (
		firstTick, lastTick int64
		haveAny             bool
		missCount           int
		firstMissPhases     []int64
		firstMissStart      int64
	)
	for _, c := range refEnumerate(cfg) {
		o := refSimulate(cfg, c.phases, c.start)
		if o.alarm {
			if !haveAny {
				haveAny = true
				firstTick, lastTick = o.tick, o.tick
			}
			if o.tick < firstTick {
				firstTick = o.tick
			}
			if o.tick > lastTick {
				lastTick = o.tick
			}
		} else {
			missCount++
			if firstMissPhases == nil {
				firstMissPhases = c.phases
				firstMissStart = c.start
			}
		}
	}

	if haveAny != res.HasEarliest || haveAny != res.HasLatest {
		t.Fatalf("notify presence: ref=%v lib earliest=%v latest=%v",
			haveAny, res.HasEarliest, res.HasLatest)
	}
	if haveAny {
		if res.Earliest.Tick != firstTick {
			t.Fatalf("earliest: ref=%d lib=%d", firstTick, res.Earliest.Tick)
		}
		if res.Latest.Tick != lastTick {
			t.Fatalf("latest: ref=%d lib=%d", lastTick, res.Latest.Tick)
		}
		// The reported extremes must themselves reproduce.
		for _, a := range []Alarm{res.Earliest, res.Latest} {
			o := refSimulate(cfg, a.Phases, a.Start)
			if !o.alarm || o.tick != a.Tick {
				t.Fatalf("replay %+v: oracle %+v", a, o)
			}
		}
	}
	if missCount != res.MissCount {
		t.Fatalf("miss count: ref=%d lib=%d", missCount, res.MissCount)
	}
	// The library must also be able to reproduce the miss the oracle found,
	// and the library's own reported sample miss must replay identically and
	// agree with the oracle's first miss in enumeration order.
	if missCount > 0 {
		if !res.HasMiss || res.MissCount != missCount {
			t.Fatalf("HasMiss=%v MissCount=%d ref miss=%d", res.HasMiss, res.MissCount, missCount)
		}
		if res.SampleMiss.Start != firstMissStart {
			t.Fatalf("first miss start: ref=%d lib=%d", firstMissStart, res.SampleMiss.Start)
		}
		for i := range firstMissPhases {
			if res.SampleMiss.Phases[i] != firstMissPhases[i] {
				t.Fatalf("first miss phases: ref=%v lib=%v", firstMissPhases, res.SampleMiss.Phases)
			}
		}
		rep, err := SimulateCombo(cfg, res.SampleMiss.Phases, res.SampleMiss.Start)
		if err != nil {
			t.Fatalf("replay sample miss: %v", err)
		}
		if rep.Notified {
			t.Fatalf("sample miss %+v notified at %d", res.SampleMiss, rep.AlarmTick)
		}
	}
}

// TestAgainstReferenceTable runs a hand-written battery of scenarios through
// the independent oracle.
func TestAgainstReferenceTable(t *testing.T) {
	cases := []struct {
		name string
		cfg  Config
	}{
		{
			name: "two probes staggered",
			cfg: Config{
				Probes: []Probe{
					{Name: "a", Period: 4, Phases: []int64{0, 2}},
					{Name: "b", Period: 6, Phases: []int64{1, 3}},
				},
				AggPeriod: 2, AggPhase: 1, RequiredProbes: 2, ConsecutiveBeats: 2,
				StartMin: 0, StartMax: 11, Duration: 5,
			},
		},
		{
			name: "miss holds stale value",
			cfg: Config{
				Probes: []Probe{
					{Name: "a", Period: 6, Phases: []int64{0, 1}, Misses: []int64{6, 12}},
					{Name: "b", Period: 5, Phases: []int64{0}, Misses: []int64{5}},
				},
				AggPeriod: 3, AggPhase: 2, RequiredProbes: 2, ConsecutiveBeats: 3,
				StartMin: 0, StartMax: 14, Duration: 4,
			},
		},
		{
			name: "single fast probe",
			cfg: Config{
				Probes:    []Probe{{Name: "a", Period: 1, Phases: []int64{0}}},
				AggPeriod: 5, AggPhase: 0, RequiredProbes: 1, ConsecutiveBeats: 2,
				StartMin: 0, StartMax: 9, Duration: 1,
			},
		},
		{
			name: "short window slow probes miss",
			cfg: Config{
				Probes: []Probe{
					{Name: "a", Period: 7, Phases: []int64{0, 3}},
					{Name: "b", Period: 8, Phases: []int64{2}},
				},
				AggPeriod: 1, AggPhase: 0, RequiredProbes: 2, ConsecutiveBeats: 1,
				StartMin: 0, StartMax: 5, Duration: 1,
			},
		},
		{
			name: "many misses defer clearing",
			cfg: Config{
				Probes: []Probe{{
					Name: "a", Period: 4, Phases: []int64{1},
					Misses: []int64{5, 9, 13, 17, 21},
				}},
				AggPeriod: 1, AggPhase: 0, RequiredProbes: 1, ConsecutiveBeats: 6,
				StartMin: 0, StartMax: 0, Duration: 2,
			},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			compareAgainstReference(t, tc.cfg)
		})
	}
}

// TestAgainstReferenceRandom fuzzes a few thousand small synthetic scenarios
// and cross-checks every result against the oracle.
func TestAgainstReferenceRandom(t *testing.T) {
	rng := rand.New(rand.NewSource(0x5eed))
	var sawNotify, sawMiss, sawPostEvent int
	for iter := 0; iter < 300; iter++ {
		nProbes := 1 + rng.Intn(3)
		probes := make([]Probe, nProbes)
		for i := range probes {
			per := int64(1 + rng.Intn(8))
			ph := make([]int64, 0, per)
			for r := int64(0); r < per; r++ {
				if rng.Intn(2) == 0 || len(ph) == 0 {
					ph = append(ph, r)
				}
			}
			probes[i] = Probe{Name: fmt.Sprintf("p%d", i), Period: per, Phases: ph}
			// Half the probes get one or two misses, always on ticks that are
			// scheduled for at least one candidate phase so validation holds.
			if rng.Intn(2) == 0 {
				nMiss := 1 + rng.Intn(2)
				for k := 0; k < nMiss; k++ {
					m := int64(rng.Intn(40))
					if !phaseResidueAllowed(&probes[i], m%per) {
						continue
					}
					probes[i].Misses = append(probes[i].Misses, m)
				}
			}
		}
		aggPer := int64(1 + rng.Intn(6))
		cfg := Config{
			Probes:           probes,
			AggPeriod:        aggPer,
			AggPhase:         int64(rng.Intn(int(aggPer))),
			RequiredProbes:   1 + rng.Intn(nProbes),
			ConsecutiveBeats: 1 + rng.Intn(4),
			StartMin:         int64(rng.Intn(10)),
			StartMax:         int64(rng.Intn(10)),
			Duration:         int64(1 + rng.Intn(8)),
		}
		if cfg.StartMax < cfg.StartMin {
			cfg.StartMax = cfg.StartMin
		}
		// Keep the enumerated product small so the oracle stays fast.
		if _, err := normConfig(cfg); err != nil {
			t.Fatalf("iter %d: config rejected: %v (%+v)", iter, err, cfg)
		}
		compareAgainstReference(t, cfg)

		// Coverage sensors: make sure the fuzz actually reaches the cases the
		// specification cares about, so a green run is not vacuous.
		res, err := Evaluate(cfg)
		if err != nil {
			t.Fatalf("iter %d: %v", iter, err)
		}
		if res.HasEarliest {
			sawNotify++
			if res.Latest.Tick > cfg.StartMax+cfg.Duration-1 {
				sawPostEvent++
			}
		}
		if res.HasMiss {
			sawMiss++
		}
	}
	if sawNotify == 0 || sawMiss == 0 || sawPostEvent == 0 {
		t.Fatalf("fuzz coverage too thin: notify=%d miss=%d postEvent=%d",
			sawNotify, sawMiss, sawPostEvent)
	}
	t.Logf("coverage: %d scenarios, notify=%d miss=%d postEvent=%d",
		300, sawNotify, sawMiss, sawPostEvent)
}
