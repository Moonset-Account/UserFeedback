"""Threshold acceptance for a two-threshold, one-retry access-control reader.

The reader is shared by several sites and uses one global pair of thresholds
``(accept_at, reject_below)``:

* a reading at or above ``accept_at`` is accepted immediately;
* otherwise the reader retries once;
* if both readings are strictly below ``reject_below`` the trial is rejected;
* anything else is sent to manual review.

Raw readings are integers inside the calibration interval of each trial, and
every reading of a trial carries the same bounded integer device bias.  Counts
are the worst case over all admissible readings and biases.

Main entry points
-----------------

``solve(sites, trials, table, bias_limit)``
    Evaluate a finite threshold table, keep the pairs that respect every
    site's false-accept cap, minimise the largest per-site manual-review
    count, break ties by table order, and return the choice with a witness.

``evaluate_table(sites, trials, table, bias_limit)``
    Per-pair, per-site worst-case false accepts / false rejects / manual
    reviews without selecting anything.

``find_average_trap(sites, trials, table, bias_limit)``
    Return a pair where the pooled average passes while a single site crosses,
    with a witness realising that situation.
"""

from .errors import ThresholdError, ThresholdSolveError
from .model import (
    Decision,
    Interval,
    Site,
    Thresholds,
    Trial,
    decide,
)
from .optimise import (
    AverageTrap,
    CandidateResult,
    Choice,
    SiteStats,
    TrialWitness,
    build_witness,
    evaluate_pair,
    evaluate_table,
    find_average_trap,
    solve,
)
from .reachability import achievable_outcomes, witness_readings

__all__ = [
    "AverageTrap",
    "CandidateResult",
    "Choice",
    "Decision",
    "Interval",
    "Site",
    "SiteStats",
    "ThresholdError",
    "ThresholdSolveError",
    "Thresholds",
    "Trial",
    "TrialWitness",
    "achievable_outcomes",
    "build_witness",
    "decide",
    "evaluate_pair",
    "evaluate_table",
    "find_average_trap",
    "solve",
    "witness_readings",
]
