"""Per-trial reachability of each reader outcome.

Returns, without enumerating readings or biases, which outcomes an adversary
can force for one trial.  The modelling assumptions are:

* raw readings are any integers inside the trial's closed interval;
* every reading of a trial gets the same integer device bias ``b`` with
  ``-bias_limit <= b <= bias_limit``;
* different trials are independent, so worst-case counts are per-trial sums.
"""

from __future__ import annotations

from typing import Sequence

from .errors import ThresholdError
from .model import Decision, Thresholds, Trial, decide


def achievable_outcomes(
    trial: Trial,
    thresholds: Thresholds,
    bias_limit: int,
) -> frozenset[Decision]:
    """Outcomes some admissible ``(readings, bias)`` pair produces."""

    if isinstance(bias_limit, bool) or not isinstance(bias_limit, int):
        raise ThresholdError(f"bias_limit must be an integer, got {bias_limit!r}")
    if bias_limit < 0:
        raise ThresholdError(f"bias_limit must be >= 0, got {bias_limit}")

    low = trial.interval.low
    high = trial.interval.high
    accept = thresholds.accept_at
    reject = thresholds.reject_below

    outcomes: set[Decision] = set()

    # Acceptance only looks at the first reading: max effective is high + bias.
    if high + bias_limit >= accept:
        outcomes.add(Decision.ACCEPT)

    if trial.attempts >= 2:
        # Rejection needs two readings, both strictly below the reject line.
        if low - bias_limit < reject:
            outcomes.add(Decision.REJECT)
        # Manual review: first reading below accept, second reading in
        # [reject, accept - 1]; this needs reject < accept (when the bands
        # coincide, a below-accept value is automatically below reject).
        if reject < accept:
            lowest = max(-bias_limit, reject - high)
            highest = min(bias_limit, accept - 1 - low)
            if lowest <= highest:
                outcomes.add(Decision.MANUAL)
    else:
        # A single below-accept reading can never be rejected: no retry exists.
        if low - bias_limit < accept:
            outcomes.add(Decision.MANUAL)

    if not outcomes:
        raise ThresholdError(
            f"trial {trial!r} has no achievable outcome under {thresholds!r}; "
            "this indicates a malformed interval"
        )
    return frozenset(outcomes)


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def witness_readings(
    trial: Trial,
    outcome: Decision,
    thresholds: Thresholds,
    bias_limit: int,
) -> tuple[tuple[int, ...], int, tuple[int, ...]]:
    """Concrete ``(raw_readings, bias, effective_readings)`` forcing ``outcome``."""

    if outcome not in achievable_outcomes(trial, thresholds, bias_limit):
        raise ThresholdError(
            f"outcome {outcome.value!r} is not achievable for trial {trial!r} "
            f"under {thresholds!r} with bias_limit={bias_limit}"
        )

    low = trial.interval.low
    high = trial.interval.high
    accept = thresholds.accept_at
    reject = thresholds.reject_below
    limit = bias_limit

    if outcome is Decision.ACCEPT:
        bias = _clamp(accept - high, -limit, limit)
        raw: tuple[int, ...] = (high,)
    elif outcome is Decision.REJECT:
        bias = -limit
        raw = (low, low)
    elif trial.attempts == 1:
        bias = -limit
        raw = (low,)
    else:
        bias = max(-limit, reject - high)
        first = min(high, accept - 1 - bias)
        second = max(low, reject - bias)
        raw = (first, second)

    effective = tuple(value + bias for value in raw)
    # Defensive check: never hand back a witness that does not realise itself.
    if decide(effective, thresholds) is not outcome:
        raise ThresholdError(
            "internal error: witness does not realise the intended outcome "
            f"(trial={trial!r}, outcome={outcome.value!r}, raw={raw}, "
            f"bias={bias}, effective={effective})"
        )
    return raw, bias, effective
