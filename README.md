# Threshold acceptance for a two-threshold access-control reader

A Python 3.11 module that designs/validates the threshold pair used by a
two-threshold, one-retry access-control reader shared across sites. It works
from the calibration group's synthetic trial data only: for each trial we know
a closed integer interval of possible similarity readings, the genuine /
impostor label, the site, and the number of readings the trial allows
(attempt count). No real access logs are read.

## Reader policy

A single global pair `(accept_at, reject_below)` is used by every site.

1. Take the first reading.
2. If it is `>= accept_at`, **accept** immediately (no retry).
3. Otherwise retry once and take the second reading.
4. If **both** readings are `< reject_below`, **reject**.
5. Anything else goes to **manual review**.

Consequences modelled explicitly:

* The reject line is strict: a reading exactly equal to `reject_below` is not
  "below" it, so such a pair is manual review.
* A trial with `attempts == 1` cannot retry, so a single below-accept reading
  is manual review and can never be a rejection.
* `reject_below <= accept_at` is enforced; the bands may coincide.

## Worst-case readings and device bias

Raw readings are integers inside each trial's interval. Every reading of one
trial carries the *same* integer device bias `b`, bounded by `bias_limit`
(`-bias_limit <= b <= bias_limit`). Because the bias is unknown, all per-site
counts are the **worst case over all admissible readings and the bias**:

* false accepts — impostor trials whose first reading can reach `accept_at`;
* false rejects — genuine trials that can end up rejected;
* manual reviews — trials that can end up routed to manual review.

Trials are independent, so the site counts are plain sums of per-trial
reachability indicators. Reachability is computed in closed form (no
enumeration) in `threshold_acceptance/reachability.py`, and is validated
against a brute-force enumeration over small domains.

## Selection rule

For a finite threshold table (ordered list of `(accept_at, reject_below)`):

1. Keep pairs where **every** site's worst-case false accepts is within that
   site's own `max_false_accepts` cap (per-site, not a pooled average).
2. Among them minimise the **largest per-site** manual-review count.
3. Break ties by threshold-table order (the earliest entry wins).

If no pair is feasible, `ThresholdSolveError` is raised.

`solve` also builds a **witness**: one concrete `(raw readings, bias)` per trial
whose realised per-site manual-review counts equal the worst-case counts, so
the witness attains the selected optimum. `find_average_trap` returns a table
entry where the pooled mean false accepts stay within the mean cap while an
individual site crosses its own cap, together with a witness that reproduces
that crossing — the case a pooled/average rule would wrongly accept.

## Public API

```python
from threshold_acceptance import (
    Decision, Interval, Site, Thresholds, Trial,
    evaluate_pair, evaluate_table, solve, find_average_trap,
    decide, achievable_outcomes, witness_readings,
)
```

Core types

* `Interval(low, high)` — closed integer interval; validates `low <= high`.
* `Site(name, max_false_accepts)` — site name plus its false-accept cap.
* `Thresholds(accept_at, reject_below)` — one candidate pair; validates
  `reject_below <= accept_at`; iterable as `(accept_at, reject_below)`.
  A plain 2-item `(accept_at, reject_below)` tuple/list is accepted anywhere a
  threshold pair is expected.
* `Trial(site, genuine, interval, attempts=2)` — `attempts == 1` means a
  single read, `attempts >= 2` means one retry is available. `interval` may be
  an `Interval` or a 2-item sequence.

Functions

* `decide(readings, thresholds) -> Decision` — apply the policy to the
  effective (post-bias) readings: one value for a single read, two when a
  retry happened.
* `achievable_outcomes(trial, thresholds, bias_limit) -> frozenset[Decision]`
  — which outcomes the worst case can force for one trial.
* `witness_readings(trial, outcome, thresholds, bias_limit)`
  `-> (raw_readings, bias, effective_readings)` — a concrete realisation of
  `outcome`; raises `ThresholdError` if the outcome is unreachable.
* `evaluate_pair(sites, trials, thresholds, bias_limit, *, index=0)
  -> CandidateResult` — per-site worst-case counts for one pair.
* `evaluate_table(sites, trials, table, bias_limit)
  -> tuple[CandidateResult, ...]` — same for every pair, table order kept.
* `solve(sites, trials, table, bias_limit) -> Choice` — selection rule above
  plus a witness that attains the optimum.
* `find_average_trap(sites, trials, table, bias_limit) -> AverageTrap | None`
  — first pair (table order) where the average passes but a site crosses,
  with a witness; `None` when no such pair exists.

`CandidateResult` / `Choice` expose `.thresholds`, `.sites` (tuple of
`SiteStats` with `false_accepts`, `false_rejects`, `manual_reviews`,
`max_false_accepts`), `.feasible`, `.max_manual_reviews`, plus helpers
`.mean_false_accepts`, `.mean_false_accept_cap`,
`.average_passes_but_site_crosses`, `.sites_over_cap`, `.site(name)`.
`Choice.realised_counts()` and `Choice.realised_max_manual_reviews()` report
what the witness actually produces.

Errors: `ThresholdError` (bad input) and its subclass `ThresholdSolveError`
(no feasible pair; also used to guard a witness that misses the optimum).

## Running the tests

```bash
python3 -m unittest discover -s tests -v
```

Requires only the Python 3.11 standard library.

## What the tests verify

`tests/test_policy.py`
* accept-at-line immediate acceptance; retry acceptance; strict reject line;
  manual band; single-read trials never reject; malformed readings / thresholds.

`tests/test_reachability.py`
* hand-computed special cases of the closed form;
* exhaustive agreement with a brute-force oracle over all small intervals,
  attempt counts, threshold pairs and bias limits;
* every realisable outcome's witness respects the interval, a single bounded
  bias, and replays through `decide` to the intended outcome.

`tests/test_acceptance.py`
* a three-site, hand-checked calibration scenario (`ACCEPTANCE`) with the
  exact per-pair worst-case false-accept / false-reject / manual-review counts
  for every table entry, each also cross-checked against the brute-force
  oracle;
* minimax selection (minimum largest manual-review count), table-order
  tie-breaking, and that an infeasible pair (impostors over cap) is excluded;
* a scenario where the maximum and the mean disagree: all feasible pairs have
  the same largest manual-review count but different means, confirming the
  module optimises the maximum (keeps the first entry) rather than the mean;
* witness attainment of the objective and replayability;
* the average-vs-single-site trap: a pair where the pooled mean passes while
  one site crosses, with a witness reproducing the crossing, and the solver
  choosing the safe pair instead;
* input validation (duplicate/unknown sites, empty table, negative bias limit,
  bad intervals, bad table entries).

## Scope and limitations

* Coverage is worst-case and reachability-based: it answers whether an outcome
  is attainable under some admissible readings and bias, not how likely it is.
  It does not model reading distributions.
* Trials are treated as independent, so worst-case site counts add up. A
  shared bias across *different* trials is not modelled (the stated model ties
  the bias within one trial only).
* Only the policy and counting rules above are implemented; no hardware I/O,
  no network, no credential handling.
