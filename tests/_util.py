"""Shared helpers for the privacy_verify test-suite (not a test module)."""

from __future__ import annotations

import itertools
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from privacy_verify import (  # noqa: E402
    DistanceMarker,
    IntervalMarker,
    TemplateProblem,
    check_assignment,
    marker_holds,
)


def brute_force_solutions(problem: TemplateProblem) -> list[tuple[int, ...]]:
    """Independent exhaustive oracle: enumerate the whole Cartesian domain."""
    domains = [range(lo, hi + 1) for lo, hi in problem.bounds]
    solutions: list[tuple[int, ...]] = []
    for x in itertools.product(*domains):
        x = tuple(x)
        if all(marker_holds(marker, x) for marker in problem.markers):
            solutions.append(x)
    return solutions


def brute_force_projection(problem: TemplateProblem, sensitive: int | None = None) -> dict[int, tuple[int, ...]]:
    """Return ``{sensitive_value: one_raw_witness}`` via exhaustive search."""
    s = problem.sensitive if sensitive is None else sensitive
    projection: dict[int, tuple[int, ...]] = {}
    for x in brute_force_solutions(problem):
        projection.setdefault(x[s], x)
    return projection


def brute_force_exposing_subsets(problem: TemplateProblem):
    """Enumerate every marker subset and report those with a singleton projection.

    Returns a list of ``(indices, pinned_value, witness)`` in cardinality
    then lexicographic order.  An infeasible subset yields an empty
    projection and is therefore *not* counted as exposing.
    """
    m = len(problem.markers)
    found = []
    for k in range(m + 1):
        for combo in itertools.combinations(range(m), k):
            sub = TemplateProblem(
                n=problem.n,
                bounds=problem.bounds,
                markers=tuple(problem.markers[i] for i in combo),
                sensitive=problem.sensitive,
            )
            proj = brute_force_projection(sub)
            if len(proj) == 1:
                value, witness = next(iter(proj.items()))
                found.append((combo, value, witness))
    return found


def assert_all_witnesses_valid(testcase, report, problem: TemplateProblem) -> None:
    for item in report.sensitive_values:
        check = check_assignment(problem, item.witness)
        testcase.assertTrue(
            check.ok,
            msg=f"witness for sensitive value {item.value} invalid: {check.violations}",
        )
        testcase.assertEqual(item.witness[problem.sensitive], item.value)


def random_problem(rng, n: int, width: int, m: int) -> TemplateProblem:
    """Deterministic random small instance used for oracle cross-checks."""
    bounds = tuple((0, width - 1) for _ in range(n))
    markers = []
    for i in range(m):
        kind = rng.choice(["interval", "interval", "distance"])
        if kind == "interval":
            weights = tuple(rng.choice([-2, -1, 0, 1, 2]) for _ in range(n))
            center = rng.randint(-2 * n, width * n + 2 * n)
            lower = center + rng.randint(-4, 4)
            upper = lower + rng.randint(0, 5)  # may be empty/reversed
            markers.append(IntervalMarker(weights, lower, upper, label=f"r{i}"))
        else:
            ca = tuple(rng.randint(-2, width + 2) for _ in range(n))
            cb = tuple(rng.randint(-2, width + 2) for _ in range(n))
            relation = rng.choice(["lt", "eq", "le", "gt", "ge"])
            markers.append(DistanceMarker(ca, cb, relation=relation, label=f"d{i}"))
    return TemplateProblem(
        n=n,
        bounds=bounds,
        markers=tuple(markers),
        sensitive=rng.randrange(n),
        name="random",
    )
