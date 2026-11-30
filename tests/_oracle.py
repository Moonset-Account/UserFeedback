"""Brute-force oracle used by the tests.

Enumerates every admissible ``(bias, readings)`` assignment for a single trial
and reports which reader outcomes are reachable.  Deliberately written
independently of :mod:`threshold_acceptance.reachability` so the optimised
closed-form derivation is checked against the literal definition.
"""

from __future__ import annotations

from itertools import product

from threshold_acceptance import Decision, Thresholds, Trial


def brute_outcomes(trial: Trial, thresholds: Thresholds, bias_limit: int) -> set:
    """All outcomes reachable for ``trial`` by any readings/bias in range."""

    low = trial.interval.low
    high = trial.interval.high
    accept = thresholds.accept_at
    reject = thresholds.reject_below
    outcomes: set = set()

    for bias in range(-bias_limit, bias_limit + 1):
        for raw_first in range(low, high + 1):
            first = raw_first + bias
            if first >= accept:
                outcomes.add(Decision.ACCEPT)
                continue  # reaching the accept line means no retry
            if trial.attempts == 1:
                outcomes.add(Decision.MANUAL)
                continue
            for raw_second in range(low, high + 1):
                second = raw_second + bias
                if second >= accept:
                    outcomes.add(Decision.ACCEPT)
                elif first < reject and second < reject:
                    outcomes.add(Decision.REJECT)
                else:
                    outcomes.add(Decision.MANUAL)
    return outcomes


def brute_site_counts(trials, site_name, thresholds: Thresholds, bias_limit: int):
    """Worst-case ``(false_accepts, false_rejects, manual)`` for one site."""

    false_accepts = false_rejects = manual = 0
    for trial in trials:
        if trial.site != site_name:
            continue
        outcomes = brute_outcomes(trial, thresholds, bias_limit)
        if not trial.genuine and Decision.ACCEPT in outcomes:
            false_accepts += 1
        if trial.genuine and Decision.REJECT in outcomes:
            false_rejects += 1
        if Decision.MANUAL in outcomes:
            manual += 1
    return false_accepts, false_rejects, manual


def all_decision_sets(interval_low: int, interval_high: int, attempts: int):
    """Yield ``(bias, readings)`` combinations used by exhaustive witnesses."""

    for bias in range(-3, 4):
        if attempts == 1:
            for raw in range(interval_low, interval_high + 1):
                yield bias, (raw,)
        else:
            for first, second in product(
                range(interval_low, interval_high + 1), repeat=2
            ):
                yield bias, (first, second)
