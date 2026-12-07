#!/usr/bin/env python3
"""Offline synthetic validation for the SLO bucket judgement library.

Run from the workspace root:

    python3 examples/validate_synthetic.py

The script uses only local synthetic data and the standard library.  It checks
the principal interleaving/retransmission scenario and independently compares
the endpoint formula with exhaustive assignment enumeration.
"""

from __future__ import annotations

import itertools
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from slo_judge import (  # noqa: E402
    RequestDomain,
    SLOVerdict,
    build_request_domains,
    compute_quantile_bounds,
    order_statistic,
    solve_windows,
)
from tests.test_end_to_end_synthetic import synthetic_windows  # noqa: E402


def validate_main_scenario() -> None:
    windows = synthetic_windows()
    domains = build_request_domains(windows, bucket_count=8)
    assessment = solve_windows(
        windows,
        max_allowed_bucket=4,
        quantile="0.75",
        bucket_count=8,
    )
    bounds = assessment.bounds

    assert len(domains) == 12
    assert bounds.rank == 9
    assert (bounds.earliest_bucket, bounds.latest_bucket) == (4, 5)
    assert assessment.verdict is SLOVerdict.INSUFFICIENT_SAMPLING

    meet = solve_windows(windows, max_allowed_bucket=5, quantile=0.75, bucket_count=8)
    breach = solve_windows(windows, max_allowed_bucket=3, quantile=0.75, bucket_count=8)
    assert meet.verdict is SLOVerdict.GUARANTEED_MEET
    assert breach.verdict is SLOVerdict.GUARANTEED_BREACH

    for assignment in (bounds.earliest_assignment, bounds.latest_assignment):
        domain_by_id = {d.request_id: d for d in domains}
        for request_id, bucket in assignment.entries:
            assert domain_by_id[request_id].allows(bucket)
        assert order_statistic(assignment.buckets.values(), bounds.rank) == (
            assignment.quantile_bucket
        )

    print("main interleaving scenario: OK")
    print(
        "  q=0.75 rank=9 bounds="
        f"[b{bounds.earliest_bucket}, b{bounds.latest_bucket}]"
    )
    print("  SLO limit b4 ->", assessment.verdict.chinese_label)
    print("  SLO limit b5 ->", meet.verdict.chinese_label)
    print("  SLO limit b3 ->", breach.verdict.chinese_label)


def validate_exhaustive_formula() -> None:
    domains = [
        RequestDomain.merge("wide", [(0, 4)]),
        RequestDomain.merge("narrow", [(1, 2)]),
        RequestDomain.merge("overlap", [(2, 4)]),
    ]
    for rank in range(1, len(domains) + 1):
        bounds = compute_quantile_bounds(domains, rank=rank)
        choices = [range(d.low_bucket, d.high_bucket + 1) for d in domains]
        enumerated = [
            order_statistic(assignment, rank)
            for assignment in itertools.product(*choices)
        ]
        assert bounds.earliest_bucket == min(enumerated)
        assert bounds.latest_bucket == max(enumerated)
    print("exhaustive 3-request interleaving enumeration: OK")


if __name__ == "__main__":
    validate_main_scenario()
    validate_exhaustive_formula()
    print("ALL SYNTHETIC VALIDATION CHECKS PASSED")
