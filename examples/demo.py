"""Synthetic demo: print a survival curve from partially observed failures.

Run from the repository root:

    python3 examples/demo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from failure_survival import Failure, Observation, fit  # noqa: E402


def obs(start: int, end: int, **kwargs) -> Observation:
    return Observation(start=start, end=end, **kwargs)


FAILURES = [
    # Fully observed, exact recovery.
    Failure("F-01", 0, (obs(0, 30, recovered_at=4),)),
    # Two sources, overlapping; both pin the same recovery minute.
    Failure("F-02", 0, (obs(0, 4, recovered_at=4), obs(2, 30, recovered_at=4))),
    # Late entry: only joins the cohort from minute 6 onward.
    Failure("F-03", 6, (obs(6, 40, recovered_at=9),)),
    # Source stops at minute 5 without a recovery; restarts at minute 12.
    Failure("F-04", 0, (obs(0, 5), obs(12, 40, recovered_at=18))),
    # Gap covers the true recovery: interval censored, reported separately.
    Failure("F-05", 0, (obs(0, 7), obs(15, 40, found_recovered=True))),
    # Right censored: still down when observation stops.
    Failure("F-06", 0, (obs(0, 40),)),
]


def main() -> None:
    result = fit(FAILURES)

    print("minute  at-risk  recovered  fraction        survival")
    print("------  -------  ---------  --------------  --------")
    for step in result.steps:
        print(
            f"{step.minute:>6}  {step.at_risk_count:>7}  {step.recovered_count:>9}"
            f"  {str(step.fraction_removed):<14}  {step.survival_text}"
        )
        print(f"         at risk: {', '.join(step.at_risk)}")

    print()
    print("interval censored (recovery in an unobserved gap, not an exact minute):")
    for case in result.interval_censored:
        print(
            f"  {case.failure_id}: recovered in [{case.lower}, {case.upper}]"
            f" (width {case.width}); last seen unresolved {case.observed_unresolved_until},"
            f" re-attached {case.source_attach_minute}"
        )

    print()
    print("right censored (observation ended before recovery):")
    for case in result.right_censored:
        print(f"  {case.failure_id}: last observed minute {case.last_observed_minute}")

    print()
    for duration in (4, 9, 18, 40):
        probability = result.recovery_probability(duration)
        print(f"P(recovered within {duration:>2} minutes) = {probability}")


if __name__ == "__main__":
    main()
