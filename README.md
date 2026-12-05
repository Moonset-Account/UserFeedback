# overloadwatch — offline acceptance library for overload-notification timing

This is a small Go 1.20.2 library plus a demo command that answers one
operations question, offline and deterministically:

> A sustained overload is known to have happened at some tick in a given start
> range, lasting a given duration. Given each probe's sampling period and its
> candidate start phases, plus the aggregator's own period/phase, the required
> number of overloaded probes, and how many consecutive aggregation beats must
> hit — **is the overload necessarily discovered? If so, what is the earliest
> and latest notification tick across every phase and start? If it can be
> missed entirely, which phase assignment and event start allows a tick-by-tick
> reproduction?**

Everything runs on synthetic, in-process data. There is no network access, no
real account, device or external system, and no dependency beyond the Go
standard library.

## Model (exactly what the code enforces)

- Global time is a discrete integer tick counter starting at `0`.
- **Probes** each sample on their own integer `Period` and *hold* the sampled
  value until the next sample. A probe's first sample is at tick `phase`
  (`0 <= phase < Period`); every later sample is `phase + k*Period`.
- **Report values** are integers: `0` when steady, `1` when overloaded. The
  overload window is `[Start, Start+Duration-1]`, inclusive.
- **Misses** are absolute ticks listed per probe on a fixed tick table shared
  by every candidate phase. At a missed scheduled sample the probe takes no
  sample and keeps its previously held value. On a tick that is not a scheduled
  sample for a chosen phase the entry is inert. The value before any successful
  sample is `0`.
- **Aggregation**: the aggregator reads at `AggPhase + k*AggPeriod`. On any tick
  the probes sample *first* and the aggregator reads *afterwards* ("same beat:
  sample then aggregate").
- A beat **hits** when at least `RequiredProbes` probes currently hold a value
  `>= Threshold` (`Threshold` defaults to `1`). The alarm fires on the beat that
  completes `ConsecutiveBeats` consecutive hits; a non-hitting beat resets the
  run to zero.
- Because probes hold values, an overload can be reported **after** the window
  has already closed (a stale `1` held across a missed clearing sample). The
  library explicitly allows and reports such late notifications.
- Enumeration is the cartesian product of each probe's candidate phases
  (probe 0 outermost … last probe innermost) with every `Start` in
  `[StartMin, StartMax]`, with `Start` as the innermost, fastest-varying axis.
  Ties are resolved deterministically: the first combination in that order
  wins both earliest and latest.

## Public API (`package overloadwatch`, module `overloadwatch/monitor`)

- `type Config` — probes, aggregator period/phase, `RequiredProbes`,
  `ConsecutiveBeats`, `Threshold`, `StartMin`, `StartMax`, `Duration`,
  `MaxCombinations`.
- `type Probe` — `Name`, `Period`, `Phases`, `Misses`.
- `Evaluate(cfg Config) (Result, error)` — enumerates all phase/start
  combinations, returns `Result`.
- `SimulateCombo(cfg Config, phases []int64, start int64) (ComboResult, error)`
  — replays one explicit combination and returns a full tick-by-tick `Trace`.
- `FirstMiss(cfg Config, res Result) (ComboResult, error)` — convenience
  wrapper over the first fully missed combination stored in `Result`.
- `type Result` — `HasEarliest`, `Earliest` (`Alarm`), `HasLatest`,
  `Latest` (`Alarm`), `HasMiss`, `MissCount`, `SampleMiss` (`Alarm`), `Trace`,
  `CombosEvaluated`.
- `type Alarm` — `Tick`, `Phases`, `Start`.
- `type ComboResult` — `Phases`, `Start`, `Notified`, `AlarmTick`, `Trace`.
- `type TickRecord` / `type ProbeSample` — the reproducible trace of one tick
  (`Tick`, `EventActive`, per-probe `Scheduled`/`Sampled`/`Missed`/`Value`,
  and `Aggregated`/`HitCount`/`Run`/`Alarm` for the aggregator).
- Sentinels: `ErrNoProbes`, `ErrBadProbe`, `ErrBadAggregator`, `ErrBadWindow`,
  `ErrTooManyCombinations`, `ErrTooExpensive`, `ErrNoMiss`.

`Alarm.Phases` holds one phase per probe, in `Config.Probes` order.

## Validation and safety rails

`Evaluate` and `SimulateCombo` validate the whole config before doing any work
and return typed errors instead of partial answers:

- period `>= 1`; phase in `[0, Period)`; unique probe names; non-negative
  misses (misses on residues that no candidate phase samples are allowed and
  simply inert);
- `AggPeriod >= 1`; `AggPhase` in `[0, AggPeriod)`; `RequiredProbes >= 1` and
  `<=` probe count; `ConsecutiveBeats >= 1`;
- `Duration >= 1`; `StartMin >= 0`; `StartMax >= StartMin`;
- `ErrTooManyCombinations` when phases × starts exceeds `MaxCombinations`
  (default `2_000_000`);
- `ErrTooExpensive` when `combinations × tick-horizon` exceeds `MaxWorkTicks`
  (default `400_000_000`), so a plausible-looking config cannot hang the
  process.

The simulation horizon is a proven upper bound (window end plus a per-probe
clearing bound of `(len(Misses)+1)*Period`, plus aggregator slack), never a
silent truncation: configs whose bound would overflow are rejected.

## Run

```sh
go test ./...        # unit, oracle cross-check, randomized fuzz, demo test
go run ./cmd/demo    # human-readable report for a fixed synthetic scenario
```

`go run` may be blocked in some sandboxed environments; the demo logic is
covered by a test, so `go test ./...` still executes and asserts its output.

## What the tests verify (all from real execution)

- `monitor/evaluate_test.go` — hand-computed scenarios:  - first-beat notification for the trivial chain;
  - phase sensitivity spreading earliest vs latest;
  - a canonical **total miss** (period-10 probe, phase 9, one-tick event) that
    is replayed and checked tick-by-tick;
  - **stale-value late notification**: a missed clearing sample holds a `1`
    past the window, and the same config *without* the miss is shown not to
    alarm, proving the miss is what bought the extra beat;
  - a miss that *causes* a total miss (erases the only catching sample);
  - consecutive-beat counting and reset, including a 4-beat hold that fits and
    a 5-beat run that cannot;
  - deterministic tie-breaking, explicit-combination rejection, horizon
    adequacy across a long miss chain, and a multi-probe scenario with misses
    where every reported extreme is replayed.
- `monitor/evaluate_test.go` (`TestValidation`) — every error path, including
  the combination cap, the work budget, and inert out-of-phase misses.
- `monitor/oracle_test.go` — an **independent naive oracle** (separate code,
  runs 4000 ticks, no shared helpers) recomputes earliest/latest/miss for a
  fixed table of scenarios *and* 300 randomized small scenarios, then requires
  the library's answer and the oracle's answer to agree on notify presence,
  earliest tick, latest tick, miss count, and first-miss identity. Coverage
  sensors assert the fuzz actually reaches notifications, total misses, and
  post-event notifications (so a green run is not vacuous).
- `cmd/demo/demo_test.go` — runs the demo end-to-end and pins concrete output
  (`earliest … tick 3`, plus latest and a reproduced miss), so the README's
  quoted run is backed by an assertion.

## Verified demo output

Produced by `Run` on `DemoConfig` (also asserted in `cmd/demo/demo_test.go`):

```
scenario: overloadwatch: 2 probes, agg period 2 phase 1, required 2, beats 2, window [0,9]+5
combinations evaluated: 90
earliest notification: tick 3  phases=[0 0] start=0
latest notification:   tick 15  phases=[0 0] start=8
fully missed combinations: 39 (first: phases=[0 0] start=1)
tick-by-tick reproduction of the first miss:
  t= 0 active=false cpu=0(sample) mem=0(sample)
  t= 1 active=true  cpu=0(hold) mem=0(hold) | beat hits=0 run=0
  ...
  t= 8 active=false cpu=1(MISSED) mem=0(hold)
  ...
  t=18 active=false cpu=0(hold) mem=0(sample)
```

The trace at `t=8` shows the missed sample holding `cpu=1`, which is exactly the
mechanism by which a stale overload value can delay or, in other scenarios,
prevent detection.

## Scope and limits

- Offline acceptance library for the stated monitoring-chain model only; it
  does not simulate real probes or aggregators.
- Detection reasoning is purely the defensive, per-tick threshold/run logic
  above. No exploit, bypass, or attack behaviour is implemented or generated.
- Results are exact for the enumerated finite grid (candidate phases × start
  range). Ticks outside it are not considered, per the problem statement.
