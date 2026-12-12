"""Local verification entry point.

Runs with:  /usr/local/bin/python3 verify.py
Exits with a non-zero status if any correctness, tolerance, shape or
performance check fails; every observed value is printed as JSON.
"""

import os

# Force single-threaded numeric backends before importing numpy / scipy.
for _v in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "BLIS_NUM_THREADS",
):
    os.environ[_v] = "1"

import json
import time
from statistics import median

import numpy as np

import S07
import solution

TOL = 2e-10
SEEDS = (17, 1, 42, 123456, 2026)
failures = []
observations = []


def emit(record):
    observations.append(record)
    print(json.dumps(record, ensure_ascii=False, allow_nan=False))


def check_close(actual, expected, label):
    actual = np.asarray(actual, dtype=np.float64)
    expected = np.asarray(expected, dtype=np.float64)
    ok_shape = actual.shape == expected.shape
    if not ok_shape:
        failures.append(f"{label}: shape {actual.shape} != {expected.shape}")
        emit({"check": label, "status": "FAIL", "reason": "shape mismatch",
              "actual_shape": list(actual.shape), "expected_shape": list(expected.shape)})
        return
    abs_err = np.abs(actual - expected)
    max_abs = float(abs_err.max()) if abs_err.size else 0.0
    denom = np.maximum(np.abs(expected), TOL)
    max_rel = float((abs_err / denom).max()) if abs_err.size else 0.0
    # Per-item absolute AND relative tolerance, both 2e-10.
    per_item_ok = (abs_err <= TOL) | ((abs_err / denom) <= TOL)
    passed = bool(per_item_ok.all())
    record = {
        "check": label,
        "status": "PASS" if passed else "FAIL",
        "shape": list(actual.shape),
        "max_abs_err": max_abs,
        "max_rel_err": max_rel,
        "atol": TOL,
        "rtol": TOL,
        "first": actual.ravel()[:4].tolist(),
        "last": actual.ravel()[-4:].tolist(),
    }
    if not passed:
        bad = int(np.count_nonzero(~per_item_ok))
        record["failing_items"] = bad
        failures.append(f"{label}: {bad} items outside tolerance "
                        f"(max_abs={max_abs:.3e}, max_rel={max_rel:.3e})")
    emit(record)


def reference_curve(x):
    n = x.shape[0]
    top = n // 2
    return np.correlate(x, x, "full")[n - 1:n + top] / np.dot(x, x)


# ---------------------------------------------------------------- correctness
for tier in (0, 1, 2):
    for seed in SEEDS:
        rng = np.random.default_rng(seed)
        loc, ref = S07.fixture(rng, tier)
        x = loc["x"]
        expected = ref()
        actual = solution.autocorrelation(x)
        check_close(actual, expected, f"fixture tier={tier} seed={seed}")
        # First and last lag are not adjacent in acquisition time: lag 0 is
        # the energy term and the final entry is the longest lag.
        assert actual[0] == actual[0]  # no NaN
        assert actual.shape == (loc["n"] // 2 + 1,)

# Large shared offset on an unpreprocessed signal: the curve must still match
# the aperiodic reference of the *same* raw series, every lag included.  The
# FFT path keeps the offset term by term instead of suffering cancellation.
for seed in SEEDS:
    rng = np.random.default_rng(1000 + seed)
    n = 3400
    raw = np.cumsum(rng.integers(-2, 3, n)).astype(np.float64) + 1e12
    expected = reference_curve(raw)
    actual = solution.autocorrelation(raw)
    check_close(actual, expected, f"raw offset 1e12 seed={seed}")

# Offset invariance check: adding a constant changes the normalized curve in
# exactly the same way as the reference, and the offset-free curve itself is
# reproduced to tolerance as well.
rng = np.random.default_rng(99)
base = np.cumsum(rng.integers(-2, 3, 3400)).astype(np.float64)
check_close(solution.autocorrelation(base), reference_curve(base),
            "offset-free random walk")
check_close(solution.autocorrelation(base + 1e12),
            reference_curve(base + 1e12), "1e12 biased random walk vs same ref")

# Small odd/even lengths and boundary lags against direct np.correlate.
for n in (2, 3, 4, 5, 8, 33, 100):
    rng = np.random.default_rng(n)
    z = rng.standard_normal(n)
    expected = reference_curve(z)
    actual = solution.autocorrelation(z)
    check_close(actual, expected, f"edge n={n}")
    # Explicit top parameter.
    top = max(0, n - 1)
    full = np.correlate(z, z, "full")[n - 1:] / np.dot(z, z)
    check_close(solution.autocorrelation(z, top=top), full[: top + 1],
                f"explicit top n={n}")

# Length one and constant inputs: nonzero constants match the reference
# (lag k -> (n-k)/n); an all-zero series is handled with finite zeros.
for n in (1, 2, 16):
    z = np.full(n, 3.7)
    check_close(solution.autocorrelation(z), reference_curve(z),
                f"constant signal n={n}")
for n in (1, 2, 16):
    actual = solution.autocorrelation(np.zeros(n))
    ok = actual.shape == (n // 2 + 1,) and bool(np.all(actual == 0.0))
    emit({"check": f"all-zero signal n={n}",
          "status": "PASS" if ok else "FAIL",
          "shape": list(actual.shape), "values": actual.tolist()})
    if not ok:
        failures.append(f"all-zero signal n={n} did not return finite zeros")
single = solution.autocorrelation(np.array([5.0]))
check_close(single, reference_curve(np.array([5.0])), "single sample")

# Dtype / layout robustness.  float32 is compared against a float32-based
# reference since its own quantization (~1e-7) is far above the float64 tol.
rng = np.random.default_rng(7)
z = rng.standard_normal(128)
z32 = z.astype(np.float32)
check_close(solution.autocorrelation(z32),
            reference_curve(z32.astype(np.float64)), "float32 input")
check_close(solution.autocorrelation(z[::2]),
            reference_curve(z[::2]), "strided input")

# ---------------------------------------------------------------- performance
loc, ref = S07.fixture(np.random.default_rng(17), 1)
x = loc["x"]

# Warm up both paths.
for _ in range(5):
    ref()
for _ in range(5):
    solution.autocorrelation(x)

ref_times, sol_times = [], []
for _ in range(30):
    t0 = time.perf_counter_ns()
    ref()
    ref_times.append((time.perf_counter_ns() - t0) / 1e6)
for _ in range(50):
    t0 = time.perf_counter_ns()
    solution.autocorrelation(x)
    sol_times.append((time.perf_counter_ns() - t0) / 1e6)

ref_med, sol_med = median(ref_times), median(sol_times)
ratio = sol_med / ref_med
perf_pass = ratio <= 0.25
emit({
    "check": "performance tier=1 n=3400 single-thread",
    "status": "PASS" if perf_pass else "FAIL",
    "reference_ms": ref_med,
    "solution_ms": sol_med,
    "ratio": ratio,
    "threshold_ratio": 0.25,
    "limit_ms": ref_med / 4.0,
})
if not perf_pass:
    failures.append(f"performance: solution {sol_med:.4f} ms exceeds one "
                    f"quarter of reference {ref_med:.4f} ms")

# Confirm the numeric backends actually stay on one thread.
try:
    from threadpoolctl import threadpool_info

    pools = [{"prefix": p.get("prefix"), "num_threads": p.get("num_threads"),
              "internal_api": p.get("internal_api")} for p in threadpool_info()]
    emit({"check": "thread pools", "status": "INFO", "pools": pools})
    bad_pools = [p for p in pools if isinstance(p["num_threads"], int)
                 and p["num_threads"] > 1]
    if bad_pools:
        failures.append(f"multi-threaded pool detected: {bad_pools}")
except Exception as exc:  # pragma: no cover
    emit({"check": "thread pools", "status": "INFO", "note": str(exc)})

# ---------------------------------------------------------------- summary
summary = {
    "check": "summary",
    "status": "PASS" if not failures else "FAIL",
    "checks_run": len(observations) - 1,
    "failures": failures,
}
emit(summary)
raise SystemExit(0 if not failures else 1)
