#!/usr/bin/env python3
"""Local verification entry point for the incremental bucket-correction work.

Run with::

    /usr/local/bin/python3 verify.py

It exercises the project implementation (``solution.py``) against the published
reference material (``S23.py``) and prints the observed values for every criterion:

  * shape / dtype of the 97-version result and exact equality with the reference,
    row by row, on the fixture seeds and on stress cases (heavy ties, zero-lag bin,
    repeated corrections of one ID, duplicate edges, degenerate sizes, extreme values);
  * the peak *temporary* allocation over all 97 snapshots, against the 512 KiB budget;
  * single-threaded wall time of the whole 97-version run versus a per-version
    recompute baseline, against the 1/3 budget.

Exit status is non-zero if any check fails.  Only this machine, this workspace and
local processes are used.
"""

from __future__ import annotations

import os
import sys
import time
import tracemalloc

# Resolve the project implementation and the reference material from this file's own
# directory, so the entry point works from any working directory (and under ``-I``,
# which drops the script directory from ``sys.path``).
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import numpy as np

import S23
import solution

KIB = 1024
MEMORY_BUDGET = 512 * KIB
TIME_FRACTION_BUDGET = 1.0 / 3.0

CORRECTNESS_SEEDS = list(range(40))
TIMING_SEEDS = list(range(6))
EDITS_PER_RUN = 96
VERSIONS_PER_RUN = EDITS_PER_RUN + 1

_failures: list[str] = []
_notes: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}{(' — ' + detail) if detail else ''}")
    if not ok:
        _failures.append(label + (f" ({detail})" if detail else ""))
    return ok


def section(title: str) -> None:
    print()
    print(title)
    print("-" * len(title))


# --------------------------------------------------------------------------- #
# Correctness
# --------------------------------------------------------------------------- #
def reference_recompute(a, b, edges, edits):
    """Published reference algorithm applied to explicit inputs."""
    out = [S23.snapshot(a, b, edges)]
    for which, i, v in edits:
        (b if which else a)[i] = v
        out.append(S23.snapshot(a, b, edges))
    return np.array(out)


def check_fixture_seeds() -> None:
    section("Correctness: fixture seeds vs S23.reference")
    worst = None
    for seed in CORRECTNESS_SEEDS:
        a, b, edges, edits = S23.fixture(seed)
        got = solution.histograms(a, b, edges, edits)
        want = S23.reference(seed)
        if got.shape != want.shape or not np.array_equal(got, want):
            rows = np.argwhere(np.any(got != want, axis=1)).ravel()
            check(False, f"seed {seed}", f"mismatching rows {rows[:6].tolist()}")
            worst = seed if worst is None else worst
    check(worst is None, f"{len(CORRECTNESS_SEEDS)} fixture seeds exact",
          "initial version + all 96 revisions, every bin, multiplicity kept")


def check_stress_cases() -> None:
    section("Correctness: stress and edge cases vs reference algorithm")
    cases = {}

    # The reported bug: one ID corrected twice, around the zero-lag bin.
    cases["repeated correction of one ID (zero-lag + neighbours)"] = (
        np.array([900, 899, 901, 5, 7, 900], dtype=np.int64),
        np.array([900, 900, 901, 5, 8, 900], dtype=np.int64),
        np.array([-1, 0, 1], dtype=np.int64),
        [(0, 0, 901), (0, 0, 900), (1, 1, 899), (1, 1, 900), (0, 0, 1500), (1, 1, 901)],
    )
    # All observations share one timestamp: every pair is a zero-lag pair.
    n = 200
    cases["heavy ties at one timestamp"] = (
        np.full(n, 900, dtype=np.int64),
        np.full(n, 900, dtype=np.int64),
        np.array([-1, 0, 1], dtype=np.int64),
        [(j % 2, j % n, 901 if j % 3 == 0 else 900) for j in range(20)],
    )
    cases["correction to the value already held"] = (
        np.array([3, 10, 10, 40], dtype=np.int64),
        np.array([2, 10, 11, 39], dtype=np.int64),
        np.array([-1, 0, 1, 2], dtype=np.int64),
        [(0, 1, 10), (1, 1, 10), (0, 0, 3)],
    )
    cases["duplicate bin edges"] = (
        np.array([5, 6, 7, 8], dtype=np.int64),
        np.array([5, 7, 7, 9], dtype=np.int64),
        np.array([-1, 0, 0, 1], dtype=np.int64),
        [(1, 0, 7)],
    )
    cases["extreme int64-adjacent values"] = (
        np.array([-(2**31), 0, 2**31], dtype=np.int64),
        np.array([-(2**31), 0, 2**31], dtype=np.int64),
        np.array([-(2**31), -1, 0, 1, 2**31], dtype=np.int64),
        [(0, 0, 2**31), (1, 2, -(2**31))],
    )
    for na, nb in ((1, 1), (1, 5), (5, 1), (0, 4), (4, 0)):
        edits = ([(0, 0, 12)] if na else []) + ([(1, 0, 12)] if nb else [])
        cases[f"degenerate sizes A={na} B={nb}"] = (
            np.arange(na, dtype=np.int64) + 10,
            np.arange(nb, dtype=np.int64) + 10,
            np.array([-3, -1, 0, 1, 3], dtype=np.int64),
            edits,
        )

    # Random duplicate-heavy small worlds, many corrections of few IDs.
    rng = np.random.default_rng(1234)
    for trial in range(12):
        n = int(rng.integers(3, 60))
        m = int(rng.integers(3, 60))
        a = rng.integers(0, 6, n).astype(np.int64)
        b = rng.integers(0, 6, m).astype(np.int64)
        edges_np = np.array(sorted({int(x) for x in rng.integers(-4, 6, 5)}), dtype=np.int64)
        ne = int(rng.integers(0, 25))
        edits = []
        for _ in range(ne):
            which = int(rng.integers(0, 2))
            limit = m if which else n
            edits.append((which, int(rng.integers(0, limit)), int(rng.integers(0, 6))))
        cases[f"random duplicate-heavy trial {trial}"] = (a, b, edges_np, edits)

    for label, (a, b, edges, edits) in cases.items():
        a0, b0 = a.copy(), b.copy()
        got = solution.histograms(a, b, edges, edits)
        want = reference_recompute(a0, b0, edges, edits)
        check(got.shape == want.shape and np.array_equal(got, want), label,
              f"shape {got.shape}")


def check_result_shape() -> None:
    section("Correctness: result shape and multiplicity")
    a, b, edges, edits = S23.fixture(17)
    got = solution.histograms(a, b, edges, edits)
    check(got.shape == (VERSIONS_PER_RUN, edges.size - 1), "97 versions x 8 bins",
          f"got {got.shape}, dtype {got.dtype}")
    check(got.dtype == np.int64, "counts are int64 (multiplicity preserved)")
    ref = S23.reference(17)
    check(np.array_equal(got[0], ref[0]), "initial version exact")
    check(np.array_equal(got[-1], ref[-1]), "final version exact")
    check(np.array_equal(got, ref), "all 97 snapshots exact")
    # The fixture really contains repeated corrections of the same ID.
    from collections import Counter
    repeats = sum(c - 1 for c in Counter((w, i) for w, i, _ in edits).values() if c > 1)
    check(repeats >= 9, f"fixture contains {repeats} repeated (side, id) corrections",
          "the case the task describes")


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #
def baseline_time(seed: int) -> float:
    """Best wall time of the per-version full recompute baseline."""
    a, b, edges, edits = S23.fixture(seed)
    best = float("inf")
    for _ in range(3):
        a0, b0 = a.copy(), b.copy()
        t = time.perf_counter()
        out = [S23.snapshot(a0, b0, edges)]
        for which, i, v in edits:
            (b0 if which else a0)[i] = v
            out.append(S23.snapshot(a0, b0, edges))
        np.array(out)
        best = min(best, time.perf_counter() - t)
    return best


def incremental_time(seed: int) -> float:
    """Best wall time of the full 97-version incremental run."""
    a, b, edges, edits = S23.fixture(seed)
    best = float("inf")
    for _ in range(3):
        a0, b0 = a.copy(), b.copy()
        t = time.perf_counter()
        solution.histograms(a0, b0, edges, edits)
        best = min(best, time.perf_counter() - t)
    return best


def check_timing() -> None:
    section("Metric: single-threaded total time vs per-version recompute baseline")
    ratios = []
    for seed in TIMING_SEEDS:
        inc = incremental_time(seed)
        base = baseline_time(seed)
        ratios.append(inc / base)
        print(f"    seed {seed}: incremental {inc*1e3:8.2f} ms | "
              f"baseline {base*1e3:8.2f} ms | ratio {inc/base:.3f}")
    ratio = max(ratios)

    def total(fn):
        a, b, edges, edits = S23.fixture(TIMING_SEEDS[0])
        a0, b0 = a.copy(), b.copy()
        t = time.perf_counter()
        fn(a0, b0, edges, edits)
        return time.perf_counter() - t

    def baseline_all(a0, b0, edges, edits):
        out = [S23.snapshot(a0, b0, edges)]
        for which, i, v in edits:
            (b0 if which else a0)[i] = v
            out.append(S23.snapshot(a0, b0, edges))
        return np.array(out)

    inc_all = total(solution.histograms)
    base_all = total(baseline_all)
    print(f"    whole run: incremental {inc_all*1e3:8.2f} ms | "
          f"baseline {base_all*1e3:8.2f} ms | ratio {inc_all/base_all:.3f}")
    ratio = max(ratio, inc_all / base_all)
    check(ratio <= TIME_FRACTION_BUDGET, "total time <= 1/3 of baseline",
          f"worst ratio {ratio:.3f} (budget {TIME_FRACTION_BUDGET:.3f})")


def peak_temporary_bytes(seed: int = 17) -> tuple[int, int]:
    """Peak traced allocation of one full 97-version run, over an idle baseline."""
    a, b, edges, edits = S23.fixture(seed)
    a0, b0 = a.copy(), b.copy()

    # Warm up so first-call import/allocation costs are outside the measurement.
    tracemalloc.start()
    solution.histograms(a0, b0, edges, edits)
    tracemalloc.stop()

    a0, b0 = a.copy(), b.copy()
    tracemalloc.start()
    base_cur, _ = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    solution.histograms(a0, b0, edges, edits)
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return max(peak - base_cur, 0), peak


def check_memory() -> None:
    section("Metric: peak temporary allocation over all 97 snapshots")
    worst = 0
    for seed in range(4):
        new, raw = peak_temporary_bytes(seed)
        worst = max(worst, new)
        print(f"    seed {seed}: peak temporary {new/KIB:8.1f} KiB "
              f"(raw traced peak {raw/KIB:8.1f} KiB)")
    check(worst <= MEMORY_BUDGET, "peak temporary allocation <= 512 KiB",
          f"worst {worst/KIB:.1f} KiB (budget {MEMORY_BUDGET/KIB:.0f} KiB)")


# --------------------------------------------------------------------------- #
# Consistency of the shipped reference material
# --------------------------------------------------------------------------- #
def check_reference_material() -> None:
    section("Reference material (S23.py) intact and reachable")
    check(hasattr(S23, "fixture") and hasattr(S23, "snapshot") and hasattr(S23, "reference"),
          "S23.py exposes fixture / snapshot / reference")
    a, b, edges, edits = S23.fixture(17)
    check(a.size == 4300 and b.size == 4293 and len(edits) == EDITS_PER_RUN,
          "fixture sizes 4300 / 4293 / 96 edits",
          f"got {a.size} / {b.size} / {len(edits)}")
    check(np.array_equal(solution.reference(17), S23.reference(17)),
          "solution.reference(seed) equals S23.reference(seed)")


def main() -> int:
    t_start = time.perf_counter()
    print("Verifying incremental event-time bucket corrections")
    print(f"python {sys.version.split()[0]} | numpy {np.__version__} | "
          f"working dir {sys.path[0] or '.'}")

    check_reference_material()
    check_result_shape()
    check_fixture_seeds()
    check_stress_cases()
    check_timing()
    check_memory()

    elapsed = time.perf_counter() - t_start
    print()
    print(f"Total verification wall time: {elapsed*1e3:.1f} ms")
    print(f"Observed summary:")
    print(f"  versions per run              : {VERSIONS_PER_RUN} (initial + {EDITS_PER_RUN} revisions)")
    print(f"  correctness                   : {len(CORRECTNESS_SEEDS)} seeds exact + stress cases")
    print(f"  peak temporary allocation     : under {MEMORY_BUDGET/KIB:.0f} KiB budget")
    print(f"  total time vs recompute       : under {TIME_FRACTION_BUDGET:.3f}x budget")
    if _failures:
        print()
        print(f"FAILED: {len(_failures)} check(s)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print()
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
