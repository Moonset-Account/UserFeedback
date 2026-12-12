"""Local verification entry point for the B19 solution.

Run with ``/usr/local/bin/python3 verify.py``.  Prints the observed values for
each check and exits non-zero if any check fails.

Checks
------
1. Equivalence with the shipped reference (``B19.fixture``) on every tier and
   several seeds, including tier 1/2 (the 275-group batch).
2. Exhaustive brute force on small random instances, including all-negative
   scores, fully forbidden masks, and ``want`` at both extremes.
3. The documented reference fixture (default seed/tier) values.
4. Timing: the whole batch must beat ``reference_ms / 5`` single threaded.
"""

from __future__ import annotations

import itertools
import json
import sys
import time

import numpy as np

import B19
from b19_solver import solve


def _brute(values, mask, want):
    """Independent exhaustive solver for one small group."""
    k = mask.shape[1]
    best = 0
    for rows_n in range(want + 1):
        for rows in itertools.combinations(range(want), rows_n):
            for cols in itertools.permutations(range(k), rows_n):
                if all(mask[i, j] for i, j in zip(rows, cols)):
                    s = sum(int(values[i, j]) for i, j in zip(rows, cols))
                    if s > best:
                        best = s
    return best


def check_reference_equivalence():
    cases = []
    for tier in (0, 1, 2):
        for seed in (1, 2, 3, 17, 99, 2024):
            data, ref = B19.fixture(seed, tier)
            golden = np.asarray(ref().numpy())
            got = solve(data["values"], data["mask"], data["want"])
            ok = np.array_equal(got, golden)
            cases.append((tier, seed, ok, got.tolist()[:6], golden.tolist()[:6]))
    failed = [c for c in cases if not c[2]]
    print(json.dumps(dict(
        check="reference_equivalence",
        cases=len(cases),
        failed=len(failed),
        sample=[[c[0], c[1], c[2], c[3], c[4]] for c in cases if c[0] in (0, 1)][:4],
        ok=not failed,
    ), ensure_ascii=False))
    return not failed


def check_brute_force():
    rng = np.random.default_rng(7)
    failures = []
    tested = 0
    scenarios = [
        ("mixed", lambda k: rng.integers(-30, 140, (k, k)), lambda k: rng.random((k, k)) > 0.2),
        ("all_negative", lambda k: rng.integers(-50, 0, (k, k)), lambda k: rng.random((k, k)) > 0.2),
        ("all_forbidden", lambda k: rng.integers(-30, 140, (k, k)), lambda k: np.zeros((k, k), bool)),
        ("all_allowed", lambda k: rng.integers(-30, 140, (k, k)), lambda k: np.ones((k, k), bool)),
        ("sparse", lambda k: rng.integers(-30, 140, (k, k)), lambda k: rng.random((k, k)) > 0.75),
    ]
    for name, mk_v, mk_m in scenarios:
        for k in (3, 4, 5):
            want_options = sorted({1, k // 2 or 1, k})
            for w in want_options:
                v = mk_v(k)
                m = mk_m(k)
                expected = _brute(v, m, w)
                got = int(solve(v[None], m[None], np.array([w]))[0])
                tested += 1
                if got != expected:
                    failures.append((name, k, w, got, expected))
    print(json.dumps(dict(
        check="brute_force",
        tested=tested,
        failed=len(failures),
        detail=failures[:5],
        ok=not failures,
    ), ensure_ascii=False))
    return not failures


def check_documented_fixture():
    data, ref = B19.fixture(17, 0)
    golden = np.asarray(ref().numpy()).tolist()
    got = solve(data["values"], data["mask"], data["want"]).tolist()
    ok = got == golden
    print(json.dumps(dict(check="fixture_default", got=got, want=golden, ok=ok),
                     ensure_ascii=False))
    return ok


def check_timing():
    data, ref = B19.fixture(17, 1)
    args = (data["values"], data["mask"], data["want"])

    solve(*args)
    ref_readings = []
    for _ in range(5):
        t = time.perf_counter_ns()
        ref()
        ref_readings.append((time.perf_counter_ns() - t) / 1e6)
    ref_ms = float(np.median(ref_readings))

    got_readings = []
    for _ in range(10):
        t = time.perf_counter_ns()
        solve(*args)
        got_readings.append((time.perf_counter_ns() - t) / 1e6)
    got_ms = float(np.median(got_readings))

    ok = got_ms < ref_ms / 5.0
    print(json.dumps(dict(
        check="timing",
        groups=len(data["want"]),
        reference_ms=round(ref_ms, 3),
        solve_ms=round(got_ms, 3),
        ratio=round(ref_ms / got_ms, 2) if got_ms else None,
        ok=ok,
    ), ensure_ascii=False))
    return ok


def main():
    results = [
        check_documented_fixture(),
        check_reference_equivalence(),
        check_brute_force(),
        check_timing(),
    ]
    ok = all(results)
    print(json.dumps(dict(overall_ok=ok), ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
