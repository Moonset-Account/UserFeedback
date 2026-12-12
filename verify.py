"""Local verification entry for the exact rebinning implementation.

Run with:

    /usr/local/bin/python3 verify.py

It checks the implementation in ``rebin.py`` against the reference
material shipped in ``S19.py`` (exact integer counts for every tier and
several seeds), against an independent pure-Python oracle on targeted
boundary cases, and against the one-fifth runtime budget on the 70,000
reading tier.  Exits non-zero on any failed check.
"""

from __future__ import annotations

import json
import sys
import time
from bisect import bisect_right
from pathlib import Path
from statistics import median

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import S19  # noqa: E402  reference material shipped with the task
from rebin import rebin, _ulp_path  # noqa: E402


def oracle(values, edges):
    """Independent pure-Python replica of the reference binning rule."""
    n = len(edges) - 1
    out = [0] * n
    for x in values:
        j = n - 1 if x == edges[-1] else bisect_right(edges, x) - 1
        if 0 <= j < n:
            out[j] += 1
    return out


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def fixture_tests():
    observations = {}
    for tier in (0, 1, 2):
        for seed in (17, 1, 99, 2026):
            data, ref = S19.fixture(np.random.default_rng(seed), tier)
            values, edges = data["values"], data["edges"]
            expected = np.asarray(ref(), dtype=np.int64)
            got = rebin(values, edges)

            check(got.shape == (128,), f"tier {tier} seed {seed}: shape {got.shape}")
            check(got.dtype == np.int64, f"tier {tier} seed {seed}: dtype {got.dtype}")
            check(np.array_equal(got, expected),
                  f"tier {tier} seed {seed}: counts differ from reference")
            # Every count is an exact non-negative integer and totals agree.
            check(int(got.sum()) == int(expected.sum()),
                  f"tier {tier} seed {seed}: totals differ")
            observations[f"tier{tier}_seed{seed}"] = {
                "n_values": int(values.size),
                "in_range_total": int(got.sum()),
                "first_12_counts": got[:12].tolist(),
            }
    # Path coverage: large offset uses exact ULP arithmetic, tier 0 cannot.
    data1, _ = S19.fixture(np.random.default_rng(17), 1)
    data0, _ = S19.fixture(np.random.default_rng(17), 0)
    check(_ulp_path(data1["values"], data1["edges"], 128) is not None,
          "large-offset fixture should take the ULP fast path")
    check(_ulp_path(data0["values"], data0["edges"], 30 - 1) is None,
          "zero-origin fixture should fall back to the generic path")
    return observations


def boundary_tests():
    start = np.float64(2.0 ** 48)
    cases = []

    # 1. ULP path with every boundary rule exercised explicitly.
    edges = start + np.arange(129, dtype=np.float64) / 4.0
    values = np.array([
        start - 0.0625,                                   # below range -> dropped
        start,                                            # left edge -> bin 0
        start + 0.25,                                     # interior edge -> bin 1
        np.nextafter(start + 0.25, -np.inf),              # one ULP under -> bin 0
        start + 0.3,                                      # inside bin 1
        edges[-1],                                        # right endpoint -> last bin
        np.nextafter(edges[-1], -np.inf),                 # under endpoint -> last bin
        edges[-1] + 1.0,                                  # above range -> dropped
    ])
    cases.append(("ulp_boundaries", values, edges))

    # 2. Generic path, edges crossing binade boundaries.
    edges2 = np.array([1.0, 2.0, 3.0, 4.0])
    values2 = np.array([
        0.5, 1.0, 1.5, np.nextafter(2.0, -np.inf), 2.0,
        2.9, 3.0, 4.0, 4.5, np.nan,
    ])
    cases.append(("cross_binade", values2, edges2))

    # 3. Negative edges and readings.
    edges3 = np.array([-4.0, -2.0, 0.0, 2.0])
    values3 = np.array([
        -4.0, -3.0, -2.0, np.nextafter(0.0, -np.inf),
        0.0, 1.5, 2.0, 2.1, -5.0,
    ])
    cases.append(("negative_edges", values3, edges3))

    # 4. Single-binade but non-uniform ULP spacing forces the fallback.
    edges4 = start + np.array([0.0, 0.1, 0.25, 0.7, 1.0, 2.0, 5.0, 10.0, 32.0])
    rng = np.random.default_rng(7)
    values4 = start + rng.uniform(-0.2, 32.2, 2000)
    values4[::13] = edges4[rng.integers(0, edges4.size, size=values4[::13].size)]
    cases.append(("nonuniform_ulp", values4, edges4))

    observations = {}
    for name, vals, edgs in cases:
        got = rebin(vals, edgs)
        expected = np.asarray(oracle(vals.tolist(), edgs.tolist()), dtype=np.int64)
        check(got.dtype == np.int64, f"{name}: dtype {got.dtype}")
        check(np.array_equal(got, expected),
              f"{name}: {got.tolist()} != {expected.tolist()}")
        check(int(got.sum()) == int(expected.sum()), f"{name}: totals differ")
        observations[name] = {
            "bins": int(edgs.size - 1),
            "counts": got.tolist(),
            "total": int(got.sum()),
            "ulp_path_used": _ulp_path(vals, edgs, int(edgs.size) - 1) is not None,
        }

    # 5. Empty input yields exact zero counts.
    empty_counts = rebin(np.array([], dtype=np.float64),
                         start + np.arange(129, dtype=np.float64) / 4.0)
    check(empty_counts.shape == (128,) and int(empty_counts.sum()) == 0,
          "empty input must give 128 zero counts")
    observations["empty_input"] = empty_counts.tolist()
    return observations


def timing_test():
    data, ref = S19.fixture(np.random.default_rng(17), 1)
    values, edges = data["values"], data["edges"]
    expected = np.asarray(ref(), dtype=np.int64)

    ref_readings, impl_readings = [], []
    for _ in range(5):
        t0 = time.perf_counter_ns()
        ref_result = ref()
        ref_readings.append((time.perf_counter_ns() - t0) / 1e6)
    for _ in range(31):
        t0 = time.perf_counter_ns()
        got = rebin(values, edges)
        impl_readings.append((time.perf_counter_ns() - t0) / 1e6)
        check(np.array_equal(got, expected), "timed run produced wrong counts")

    ref_ms = median(ref_readings)
    impl_ms = median(impl_readings)
    speedup = ref_ms / impl_ms
    check(speedup >= 5.0,
          f"runtime budget violated: {impl_ms:.4f} ms vs one-fifth of "
          f"{ref_ms:.4f} ms ({ref_ms / 5:.4f} ms)")
    return {
        "reference_median_ms": round(ref_ms, 6),
        "implementation_median_ms": round(impl_ms, 6),
        "budget_ms": round(ref_ms / 5.0, 6),
        "speedup_x": round(speedup, 2),
        "reads": int(values.size),
        "bins": 128,
        "full_counts": expected.tolist(),
    }


def main():
    report = {}
    try:
        report["fixture_tests"] = fixture_tests()
        report["boundary_tests"] = boundary_tests()
        report["timing"] = timing_test()
    except AssertionError as exc:
        print("VERIFY FAILED:", exc)
        return 1
    report["status"] = "PASS"
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("\nAll checks passed: exact 128 integer counts and runtime "
          f"<= one-fifth of the on-machine reference "
          f"(speedup {report['timing']['speedup_x']}x).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
