#!/usr/local/bin/python3
"""Local verification entry point for the Kuiper-statistic implementation.

Run with::

    /usr/local/bin/python3 verify.py

It exercises ``kuiper.py`` against the reference definition shipped in
``S09.py`` (kept untouched), checks exact agreement with a rational
computation on identical observations, checks invariance under clock-face
rotation and tie shuffling, checks boundary cases, and compares the
single-threaded runtime against the reference baseline.

Observed values are printed as JSON.  The process exits non-zero if any
check fails.
"""

from __future__ import annotations

import json
import sys
import warnings
from fractions import Fraction
from time import perf_counter

import numpy as np

import S09
from kuiper import kuiper_two_sample as kuiper

TOL = 1e-12
SPEEDUP_FACTOR = 10.0  # our batch must be at least 10x faster than baseline

failures: list[str] = []
observations: list[dict] = []


def make_samples(seed: int, tier: int):
    """Reproduce S09.fixture's random draws exactly."""
    rng = np.random.default_rng(seed)
    n = 34 if not tier else 4200
    origin = int(rng.integers(0, 4096))
    x = (rng.integers(0, 3500, n) + origin) % 4096
    y = (rng.integers(10, 3650, n + 80) + origin) % 4096
    return x, y


def exact_statistic(x, y) -> Fraction:
    """Exact rational Kuiper statistic, no floating-point division involved.

    Counts come from a sorted search (exact integers); the differences are
    kept as ``Fraction`` so the comparison is exact.
    """
    xs = np.sort(np.asarray(x).ravel())
    ys = np.sort(np.asarray(y).ravel())
    nx, ny = int(xs.size), int(ys.size)
    if nx == 0 and ny == 0:
        return Fraction(0)
    if nx == 0 or ny == 0:
        return None  # undefined
    support = np.union1d(xs, ys)
    cx = np.searchsorted(xs, support, side="right")
    cy = np.searchsorted(ys, support, side="right")
    diffs = [Fraction(int(a), nx) - Fraction(int(b), ny) for a, b in zip(cx, cy)]
    lo = min(diffs + [Fraction(0)])
    hi = max(diffs + [Fraction(0)])
    return hi - lo


def reference_float(x, y):
    """S09's own reference closure, evaluated on the given observations."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        support = np.unique(np.r_[x, y])
        vals = [np.mean(np.asarray(x) <= v) - np.mean(np.asarray(y) <= v) for v in support]
        return float(max(vals + [0]) - min(vals + [0]))


def check(name: str, ok: bool, detail: str) -> None:
    observations.append({"check": name, "ok": bool(ok), "detail": detail})
    if not ok:
        failures.append(f"{name}: {detail}")


def main() -> int:
    # ---------------------------------------------------------------- accuracy
    seeds = [17, 0, 1, 2, 3, 7, 42, 1234, 2026, 9999]
    worst_exact = 0.0
    worst_ref = 0.0
    count = 0
    for seed in seeds:
        for tier in (0, 1, 2):
            x, y = make_samples(seed, tier)
            got = kuiper(x, y)
            ref = reference_float(x, y)
            ex = exact_statistic(x, y)
            exf = float(ex)
            worst_exact = max(worst_exact, abs(got - exf))
            worst_ref = max(worst_ref, abs(got - ref))
            count += 1
            if not (np.isfinite(got) and abs(got - exf) <= TOL and abs(got - ref) <= TOL):
                failures.append(
                    f"accuracy seed={seed} tier={tier} got={got!r} exact={exf!r} ref={ref!r}"
                )
    check(
        "accuracy_vs_reference",
        not any("accuracy seed" in f for f in failures),
        f"{count} sample pairs; max|got-exact|={worst_exact:.3e}, "
        f"max|got-ref|={worst_ref:.3e}",
    )
    observations[-1]["worst_exact"] = worst_exact
    observations[-1]["worst_ref"] = worst_ref
    observations[-1]["pairs"] = count

    # ------------------------------------------- rotation & tie-order invariance
    rot_worst = 0.0
    shuf_worst = 0.0
    inv_count = 0
    for seed in (17, 0, 42, 2026):
        for tier in (0, 1):
            x, y = make_samples(seed, tier)
            base = kuiper(x, y)
            for shift in (1, 37, 512, 1024, 2048, 4095):
                rx = (x + shift) % 4096
                ry = (y + shift) % 4096
                rot_worst = max(rot_worst, abs(kuiper(rx, ry) - base))
                inv_count += 1
            for trial in range(3):
                sx = np.random.default_rng(1000 + trial).permutation(x)
                sy = np.random.default_rng(2000 + trial).permutation(y)
                shuf_worst = max(shuf_worst, abs(kuiper(sx, sy) - base))
                inv_count += 1
    check(
        "invariance_rotation_and_tie_order",
        rot_worst == 0.0 and shuf_worst == 0.0,
        f"{inv_count} transformed pairs; max|rot-base|={rot_worst:.3e}, "
        f"max|shuffle-base|={shuf_worst:.3e}",
    )
    observations[-1]["rot_worst"] = rot_worst
    observations[-1]["shuffle_worst"] = shuf_worst

    # ------------------------------------------------------------ dense ties
    # Heavy tie mass (many readings sharing a value) must not change results.
    rng = np.random.default_rng(5)
    dense_x = rng.integers(0, 8, 4200)
    dense_y = rng.integers(0, 8, 4280)
    dense_got = kuiper(dense_x, dense_y)
    dense_ex = float(exact_statistic(dense_x, dense_y))
    check(
        "dense_ties",
        abs(dense_got - dense_ex) <= TOL,
        f"got={dense_got!r} exact={dense_ex!r}",
    )

    # --------------------------------------------------------------- boundaries
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cases = [
            ("both_empty", [], [], 0.0),
            ("x_empty", [], [1, 2, 3], float("nan")),
            ("y_empty", [1, 2, 3], [], float("nan")),
            ("single_equal", [5], [5], 0.0),
            ("single_diff", [1], [2], 1.0),
            ("constant_equal", [7] * 10, [7] * 10, 0.0),
            ("constant_diff", [7] * 10, [9] * 10, 1.0),
            ("disjoint", [0, 2, 4], [1, 3, 5], 1.0 / 3.0),
            ("ties", [3, 3, 3], [3, 3, 4], 1.0 / 3.0),
        ]
        for name, x, y, want in cases:
            got = kuiper(np.asarray(x), np.asarray(y))
            ok = (np.isnan(got) and np.isnan(want)) or abs(got - want) <= TOL
            check(f"boundary_{name}", ok, f"got={got!r} want={want!r}")

    # ---------------------------------------------------------------- timing
    x, y = make_samples(17, 1)

    def batch():
        return kuiper(x, y)

    for _ in range(5):
        batch()
    samples = 40
    t0 = perf_counter()
    for _ in range(samples):
        batch()
    ours_ms = (perf_counter() - t0) / samples * 1e3

    _, ref = S09.fixture(np.random.default_rng(17), 1)
    for _ in range(2):
        ref()
    rr = 15
    t0 = perf_counter()
    for _ in range(rr):
        ref()
    base_ms = (perf_counter() - t0) / rr * 1e3

    ratio = ours_ms / base_ms
    check(
        "speed_vs_baseline",
        ratio <= 1.0 / SPEEDUP_FACTOR,
        f"ours={ours_ms:.4f} ms, baseline={base_ms:.4f} ms, ratio={ratio:.5f} "
        f"(limit {1.0 / SPEEDUP_FACTOR:.2f})",
    )
    observations[-1]["ours_ms"] = ours_ms
    observations[-1]["baseline_ms"] = base_ms
    observations[-1]["ratio"] = ratio

    print(json.dumps({"observations": observations, "failures": failures},
                     ensure_ascii=False, indent=2, allow_nan=False))
    if failures:
        print(f"\nFAILED ({len(failures)} check(s))", file=sys.stderr)
        return 1
    print("\nALL CHECKS PASSED", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
