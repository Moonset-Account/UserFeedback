"""Local verification entry for the pairwise-slope median task.

Run with::

    /usr/local/bin/python3 verify.py

Exit status is non-zero if any check fails.  Every printed numeric quantity is
an observed value from a real run of the project implementation (solution.py)
or, where labelled, the shipped reference S29.py.
"""

from __future__ import annotations

import importlib.util
import json
import resource
import statistics
import subprocess
import sys
import time
import tracemalloc
from fractions import Fraction
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
TEN_MIB = 10 * 1024 * 1024
REL_TOL = 1e-11

FAILURES: list[str] = []


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


solution = load_module("solution_under_test", ROOT / "solution.py")
S29 = load_module("s29_reference", ROOT / "S29.py")
median_pairwise_slope = solution.median_pairwise_slope


def report(name: str, ok: bool, detail: str = "") -> None:
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


def rel_err(got: float, expected: float) -> float:
    if expected == 0.0:
        return abs(got - expected)
    return abs(got - expected) / abs(expected)


def exact_median(t, y) -> Fraction:
    """Independent ground truth: exact rational median of every valid slope."""
    slopes = []
    n = len(t)
    for i in range(n):
        for j in range(i):
            if t[i] != t[j]:
                slopes.append(Fraction(int(y[i]) - int(y[j]),
                                       int(t[i]) - int(t[j])))
    return statistics.median(slopes)


# ----------------------------------------------------------------------
# 1. Agreement with the shipped S29 reference across tiers and seeds.
# ----------------------------------------------------------------------
print("== reference cross-check (S29.py brute force) ==")
for tier, seeds in ((0, [1, 2, 3, 17, 42]), (1, [17, 7, 99]), (2, [17])):
    for seed in seeds:
        data, ref = S29.fixture(np.random.default_rng(seed), tier)
        expected = ref()[0]
        t0 = time.perf_counter_ns()
        got = median_pairwise_slope(data["t"], data["y"])
        sol_ms = (time.perf_counter_ns() - t0) / 1e6
        err = rel_err(got, expected)
        report(
            f"tier={tier} seed={seed} n={data['n']}",
            err <= REL_TOL,
            f"got={got!r} ref={expected!r} rel_err={err:.3e} sol_ms={sol_ms:.2f}",
        )

# ----------------------------------------------------------------------
# 2. Exact rational ground truth on small / adversarial inputs.
# ----------------------------------------------------------------------
print("== exact rational (Fraction) ground truth ==")
rng = np.random.default_rng(1234)
for case_id, n, span, offset in [
    ("small dense times", 40, 12, 0),
    ("many repeated times", 60, 8, 0),
    ("offset 2**52", 120, 40, 2 ** 52),
    ("offset 2**53", 120, 40, 2 ** 53),
    ("offset 2**60", 120, 40, 2 ** 60),
]:
    t = rng.integers(0, span, n)
    y = rng.integers(-100, 100, n) + t * 3 + offset
    exact = exact_median(t.tolist(), y.tolist())
    got = median_pairwise_slope(t, y)
    err = rel_err(got, float(exact))
    report(case_id, err <= REL_TOL,
           f"got={got!r} exact={float(exact)!r} rel_err={err:.3e}")

# Hand-computed duplicate-time semantics:
# t=[0,1,1], y=[0,1,3] -> slopes 1.0 and 3.0, median 2.0
got = median_pairwise_slope([0, 1, 1], [0, 1, 3])
report("duplicate times hand case A", got == 2.0, f"got={got!r}")
# t=[0,0,2], y=[0,4,2] -> slopes 1.0 and -1.0, median 0.0
got = median_pairwise_slope([0, 0, 2], [0, 4, 2])
report("duplicate times hand case B", got == 0.0, f"got={got!r}")
# Unsorted input must give the same answer as sorted input.
t_u = np.array([5, 0, 3, 0, 3, 1], dtype=np.int64)
y_u = np.array([9, 1, 7, 2, 8, 4], dtype=np.int64)
order = np.argsort(t_u)
v_unsorted = median_pairwise_slope(t_u, y_u)
v_sorted = median_pairwise_slope(t_u[order], y_u[order])
report("unsorted times invariant", v_unsorted == v_sorted,
       f"unsorted={v_unsorted!r} sorted={v_sorted!r}")
# Floating point inputs carrying a huge offset match integer inputs.
data, _ = S29.fixture(np.random.default_rng(17), 1)
v_int = median_pairwise_slope(data["t"], data["y"])
v_flt = median_pairwise_slope(data["t"].astype(np.float64),
                              data["y"].astype(np.float64))
report("float64 integral input path", v_int == v_flt,
       f"int={v_int!r} float={v_flt!r}")

# ----------------------------------------------------------------------
# 3. Error handling for degenerate inputs.
# ----------------------------------------------------------------------
print("== degenerate input handling ==")
for name, t, y in [
    ("single observation", [1], [1]),
    ("all times identical", [5, 5, 5], [1, 2, 3]),
]:
    try:
        median_pairwise_slope(t, y)
        report(name, False, "no exception raised")
    except ValueError:
        report(name, True, "ValueError as expected")

# ----------------------------------------------------------------------
# 4. Allocation budget: analytical compact-byte bound plus live probes.
# ----------------------------------------------------------------------
print("== allocation budget (10 MiB peak) ==")
n = 1350
max_pairs = n * (n - 1) // 2
slope_buffer_bytes = max_pairs * 8  # one float64 per slope, exact-size alloc
# Conservative per-iteration scratch (i <= n-1): bool mask plus up to seven
# float64/int64-sized temporary arrays created by indexing and the division.
scratch_bytes = (n - 1) * (1 + 7 * 8)
analytical_peak = slope_buffer_bytes + scratch_bytes
print(f"pairs at most                : {max_pairs}")
print(f"slope buffer (float64)       : {slope_buffer_bytes} bytes "
      f"({slope_buffer_bytes / 1024**2:.3f} MiB)")
print(f"max chunk scratch (conserv.) : {scratch_bytes} bytes "
      f"({scratch_bytes / 1024**2:.3f} MiB)")
print(f"analytical compact peak      : {analytical_peak} bytes "
      f"({analytical_peak / 1024**2:.3f} MiB)")
report("analytical compact peak <= 10 MiB", analytical_peak <= TEN_MIB)

# Observed Python-level allocation tracing (numpy C buffers may be invisible
# to tracemalloc, hence the additional analytical and RSS probes below).
data, ref = S29.fixture(np.random.default_rng(17), 1)
tracemalloc.start()
got = median_pairwise_slope(data["t"], data["y"])
_, py_peak = tracemalloc.get_traced_memory()
tracemalloc.stop()
print(f"tracemalloc Python peak       : {py_peak} bytes "
      f"({py_peak / 1024**2:.3f} MiB), result={got!r}")
report("tracemalloc peak <= 10 MiB", py_peak <= TEN_MIB)

probe = r"""
import resource, sys
sys.path.insert(0, %(root)r)
import numpy as np
from solution import median_pairwise_slope
# Warm up every lazy numpy/Python allocation so the baseline matches.
median_pairwise_slope(np.array([0, 1], dtype=np.int64),
                      np.array([0, 1], dtype=np.int64))
if %(worker)d:
    rng = np.random.default_rng(17)
    n = 1350
    t = rng.integers(0, 2000, n)
    y = rng.integers(-55, 55, n) + t * 3 + 2 ** 52
    value = median_pairwise_slope(t, y)
else:
    value = None
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
print(value)
"""
unit = 1 if sys.platform == "darwin" else 1024  # macOS: bytes, linux: KiB


def run_probe(worker: bool) -> tuple[int, float | None]:
    out = subprocess.run(
        [sys.executable, "-I", "-c", probe % {"root": str(ROOT), "worker": int(worker)}],
        capture_output=True, text=True, check=True,
    )
    lines = out.stdout.strip().splitlines()
    rss = int(lines[0]) * unit
    value = None if lines[1] == "None" else float(lines[1])
    return rss, value


base_rss, _ = run_probe(False)
work_rss, probe_value = run_probe(True)
rss_delta = work_rss - base_rss
print(f"subprocess baseline RSS       : {base_rss} bytes ({base_rss / 1024**2:.3f} MiB)")
print(f"subprocess worker RSS         : {work_rss} bytes ({work_rss / 1024**2:.3f} MiB)")
print(f"incremental RSS peak          : {rss_delta} bytes ({rss_delta / 1024**2:.3f} MiB)")
report("incremental RSS peak <= 10 MiB", rss_delta <= TEN_MIB,
       f"probe result={probe_value!r}")
report("probe result matches reference",
       rel_err(probe_value, ref()[0]) <= REL_TOL,
       f"ref={ref()[0]!r}")

# ----------------------------------------------------------------------
# 5. Timing on the full 1350-point tier.
# ----------------------------------------------------------------------
print("== timing (full tier, median of 3 runs) ==")
timings = []
for _ in range(3):
    t0 = time.perf_counter_ns()
    value = median_pairwise_slope(data["t"], data["y"])
    timings.append((time.perf_counter_ns() - t0) / 1e6)
print(json.dumps({"n": int(data["n"]), "value": value,
                  "median_ms": statistics.median(timings),
                  "all_ms": timings}))

print()
if FAILURES:
    print(f"{len(FAILURES)} check(s) FAILED: {FAILURES}")
    sys.exit(1)
print("all checks passed")
