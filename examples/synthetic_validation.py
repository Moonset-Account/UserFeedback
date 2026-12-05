#!/usr/bin/env python3
"""Offline synthetic validation for privacy_verify.

Runs a curated set of local, fully synthetic scenarios covering:

* normal bin-combination reconstruction of a sensitive dimension;
* half-open interval boundaries (inclusive lower, exclusive upper),
  negative weights/endpoints and empty/reversed intervals;
* squared-distance comparison markers (lt/eq) interleaved with intervals;
* all feasible sensitive values with independently verified witnesses;
* minimum-cardinality exposing subsets checked against exhaustive search;
* the required distinction between contradictory evidence and a sensitive
  value that is uniquely determined by a coherent marker subset.

No network access, no real accounts/devices, no third-party packages.

Run from the repository root:

    python3 examples/synthetic_validation.py

Exit code 0 means every assertion passed.
"""

from __future__ import annotations

import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from privacy_verify import (  # noqa: E402
    DistanceMarker,
    IntervalMarker,
    TemplateProblem,
    analyze,
    check_assignment,
    load_problem,
)
from tests._util import (  # noqa: E402
    brute_force_exposing_subsets,
    brute_force_projection,
    random_problem,
)

CHECKS = 0


def check(condition: bool, message: str) -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        raise AssertionError(f"FAILED check #{CHECKS}: {message}")
    print(f"  ok #{CHECKS}: {message}")


def verify_witnesses(report, problem, label: str) -> None:
    for item in report.sensitive_values:
        result = check_assignment(problem, item.witness)
        check(result.ok, f"{label}: witness for x[{problem.sensitive}]={item.value} valid")
        check(
            item.witness[problem.sensitive] == item.value,
            f"{label}: witness sensitive coordinate equals reported value {item.value}",
        )


def scenario_headline() -> None:
    print("\n[1] headline: two bins reconstruct x0=3")
    p = TemplateProblem(
        n=3,
        bounds=((0, 9), (0, 9), (0, 9)),
        markers=(
            IntervalMarker((1, 1, 0), 4, 6, label="sum-bin"),
            IntervalMarker((1, -1, 0), 1, 3, label="diff-bin"),
            IntervalMarker((0, 0, 1), 0, 9, label="free-z"),
        ),
        sensitive=0,
    )
    report = analyze(p)
    check(report.status == "unique", "full evidence status unique")
    check([v.value for v in report.sensitive_values] == [3], "only feasible sensitive value is 3")
    verify_witnesses(report, p, "headline")
    check(report.minimum_subset_cardinality == 2, "minimum exposing cardinality is 2")
    check(report.minimum_exposing_subset.indices == (0, 1), "minimum subset is the two bins")
    brute = brute_force_projection(p)
    check(set(brute) == {3}, "brute-force oracle agrees projection == {3}")


def scenario_boundaries() -> None:
    print("\n[2] boundaries: half-open endpoints, negative weights, empty bins")
    p = TemplateProblem(
        n=2,
        bounds=((-10, 10), (-10, 10)),
        markers=(IntervalMarker((-1, 0), 0, 3, label="neg-half-open"),),
        sensitive=0,
    )
    report = analyze(p)
    check(report.status == "ambiguous", "negative-weight bin leaves {-2,-1,0}")
    check([v.value for v in report.sensitive_values] == [-2, -1, 0], "projection exactly {-2,-1,0}")
    verify_witnesses(report, p, "boundaries")

    single = TemplateProblem(
        n=1, bounds=((0, 9),),
        markers=(IntervalMarker((1,), 3, 4, label="[3,4)"),), sensitive=0,
    )
    r1 = analyze(single)
    check(r1.status == "unique" and r1.sensitive_value_unique == 3, "[3,4) pins integer 3")

    for bad in (IntervalMarker((1,), 2, 2), IntervalMarker((1,), 7, 3)):
        rp = analyze(TemplateProblem(n=1, bounds=((0, 9),), markers=(bad,), sensitive=0))
        check(rp.status == "contradictory", f"empty interval {bad.summary} classified contradictory")
        check(rp.conflict is not None and rp.conflict.indices == (0,), "single empty marker is its own conflict")


def scenario_distance_interleaved() -> None:
    print("\n[3] interleaved interval + squared-distance markers")
    p = TemplateProblem(
        n=3,
        bounds=((0, 9), (0, 9), (0, 9)),
        markers=(
            DistanceMarker((0, 0, 0), (10, 0, 0), "lt", label="d0<d10x"),
            IntervalMarker((1, 1, 0), 5, 7, label="sum"),
            IntervalMarker((1, -1, 0), 0, 2, label="diff"),
            DistanceMarker((0, 0, 0), (0, 4, 0), "eq", label="equal-y"),
        ),
        sensitive=0,
    )
    report = analyze(p)
    check(report.status == "unique", "mixed marker system is jointly feasible and unique")
    check(report.sensitive_value_unique == 3, "mixed system pins x0=3")
    verify_witnesses(report, p, "interleaved")
    w = report.sensitive_values[0].witness
    check(w[1] == 2, "equality distance marker forces x1=2 in witness")
    check(report.minimum_exposing_subset.indices == (1, 2), "min exposing subset is the two intervals")
    brute = brute_force_projection(p)
    check(set(brute) == {3}, "brute-force oracle agrees")


def scenario_contradiction_vs_unique() -> None:
    print("\n[4] no feasible template: contradiction vs unique determination")
    clash = TemplateProblem(
        n=2,
        bounds=((0, 9), (0, 9)),
        markers=(
            IntervalMarker((1, 0), 1, 2, label="claim-x0=1"),
            IntervalMarker((1, 0), 2, 3, label="claim-x0=2"),
        ),
        sensitive=0,
        name="two conflicting unique claims",
    )
    report = analyze(clash)
    check(report.status == "contradictory", "full evidence classified contradictory")
    check(report.sensitive_values == [], "no full-template witness/value is fabricated")
    check(report.conflict.indices == (0, 1), "minimal conflict is both markers")
    pinned = sorted(s.pinned_value for s in report.exposing_subsets)
    check(pinned == [1, 2], "coherent singleton subsets still determine 1 and 2 separately")
    check({s.indices[0] for s in report.exposing_subsets} == {0, 1}, "both coherent subsets reported")

    unrelated = TemplateProblem(
        n=2,
        bounds=((0, 9), (0, 9)),
        markers=(
            IntervalMarker((1, 0), 3, 4, label="pin-x0=3"),
            IntervalMarker((0, 1), 0, 1, label="x1=0"),
            IntervalMarker((0, 1), 2, 3, label="x1=2"),
        ),
        sensitive=0,
    )
    r2 = analyze(unrelated)
    check(r2.status == "contradictory", "cross-dimension clash is contradictory")
    check(set(r2.conflict.indices) == {1, 2}, "conflict excludes the unrelated pinning marker")
    check(
        r2.minimum_exposing_subset is not None
        and r2.minimum_exposing_subset.indices == (0,)
        and r2.minimum_exposing_subset.pinned_value == 3,
        "unrelated marker subset alone uniquely determines x0=3",
    )


def scenario_random_oracle() -> None:
    print("\n[5] seeded random synthetic instances vs exhaustive oracle")
    rng = random.Random(20261206)
    for case in range(25):
        n = rng.randint(1, 4)
        width = rng.randint(1, 4)
        m = rng.randint(0, 6)
        p = random_problem(rng, n=n, width=width, m=m)
        report = analyze(p)
        expected_proj = brute_force_projection(p)
        check(
            {v.value for v in report.sensitive_values} == set(expected_proj),
            f"random case {case}: projection matches brute force "
            f"(n={n}, width={width}, m={m}, status={report.status})",
        )
        exhaustive_subs = brute_force_exposing_subsets(p)
        min_card = min((len(c) for c, _v, _w in exhaustive_subs), default=None)
        check(report.minimum_subset_cardinality == min_card, f"random case {case}: min subset cardinality {min_card}")
        for item in report.sensitive_values:
            witness_check = check_assignment(p, item.witness)
            check(
                witness_check.ok,
                f"random case {case}: witness valid for value {item.value}"
                + ("" if witness_check.ok else f" ({witness_check.violations})"),
            )


def scenario_example_file() -> None:
    print("\n[6] examples/example_spec.json through load_problem + analyze")
    spec_path = ROOT / "examples" / "example_spec.json"
    problem = load_problem(spec_path)
    report = analyze(problem)
    check(report.status == "unique", "example spec analyzes as unique")
    check(report.sensitive_value_unique == 3, "example spec sensitive value is 3")
    check(report.minimum_exposing_subset.indices == (0, 1), "example min subset is bins 0,1")


def scenario_ten_dimensions() -> None:
    print("\n[7] maximum dimension count n=10")
    n = 10
    p = TemplateProblem(
        n=n,
        bounds=tuple((0, 3) for _ in range(n)),
        markers=(
            IntervalMarker(tuple(1 if i in (8, 9) else 0 for i in range(n)), 2, 3, label="sum89"),
            IntervalMarker(tuple(1 if i == 9 else -1 if i == 8 else 0 for i in range(n)), 0, 1, label="diff98"),
        ),
        sensitive=9,
    )
    report = analyze(p)
    check(report.status == "unique" and report.sensitive_value_unique == 1, "n=10 last dimension pinned to 1")
    check(len(report.sensitive_values[0].witness) == 10, "witness has 10 coordinates")
    verify_witnesses(report, p, "n=10")


def main() -> int:
    start = time.perf_counter()
    try:
        scenario_headline()
        scenario_boundaries()
        scenario_distance_interleaved()
        scenario_contradiction_vs_unique()
        scenario_random_oracle()
        scenario_example_file()
        scenario_ten_dimensions()
    except AssertionError as exc:
        print(f"\nVALIDATION FAILED: {exc}")
        return 1
    elapsed = time.perf_counter() - start
    print(f"\nAll {CHECKS} synthetic validation checks passed in {elapsed:.3f}s.")
    print("Scope: local synthetic inputs only; stdlib-only solver; no network/external systems.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
