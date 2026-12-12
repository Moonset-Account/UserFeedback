#!/usr/local/bin/python3
"""Local verification entry for the S25 task.

Run from the project root with the required interpreter::

    /usr/local/bin/python3 verify.py

What it does
------------
1. Runs the project test suite (``test_s25_solver``), including an 80-digit
   mpmath oracle for boundary cases (zero / near-mantissa / signed / large
   perturbations).
2. Re-runs the *published* high-precision reference material ``S25.py`` as a
   subprocess (canonical seed 17, tier 1, 3 repeats) and records its baseline
   batch time.
3. Cross-checks the project implementation against ``S25.fixture`` + its
   66-digit mpmath reference for the published seed and several independent
   seeds / tiers.  Gate: relative error <= 1e-10, sign and order of magnitude
   preserved (also on the ~1e-16 perturbation subset).
4. Times the vectorised project batch on the same 410-group tier-1 workload and
   checks the required speed cap: project batch time <= baseline / 20.
5. Reports the failure mode of the naive float64 log-determinant subtraction
   as an observed boundary diagnostic.

All observed values are printed and written to ``verify_report.json``.  The
process exits non-zero if any required check fails.
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import traceback
from pathlib import Path
from time import perf_counter_ns

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import S25  # noqa: E402  (published reference material, kept untouched)
from s25_solver import (  # noqa: E402
    ACCURACY_TOLERANCE,
    SPEEDUP_REQUIRED,
    logdet_rankone_delta,
)
import test_s25_solver  # noqa: E402

REPORT_PATH = ROOT / "verify_report.json"

failures: list[str] = []
observations: dict = {
    "task": "S25 log-determinant difference under rank-one perturbation",
    "python": sys.version.split()[0],
    "executable": sys.executable,
    "platform": platform.platform(),
    "numpy": np.__version__,
}
try:
    import scipy  # noqa: E402
    import mpmath  # noqa: E402

    observations["scipy"] = scipy.__version__
    observations["mpmath"] = mpmath.__version__
except Exception as exc:  # pragma: no cover
    observations["optional_dep_error"] = repr(exc)


def rel_errors(got: np.ndarray, expected: np.ndarray) -> np.ndarray:
    return np.abs(got - expected) / np.abs(expected)


def time_median_ms(fn, repeats: int) -> tuple[float, list[float]]:
    fn()  # warm-up / JIT-free but pays first-call allocation
    samples = []
    for _ in range(repeats):
        start = perf_counter_ns()
        fn()
        samples.append((perf_counter_ns() - start) / 1e6)
    return float(np.median(samples)), samples


def fixture_arrays(data: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Extract (diagonal, epsilon, u) from an ``S25.fixture`` data dict.

    S25 defines the per-group diagonal baseline inline as ``low * d[:, None]``
    inside its reference closure, so the returned locals dict exposes ``low``
    and the per-group scale ``d`` rather than a ``diagonal`` key.
    """
    low = np.asarray(data["low"], dtype=np.float64)
    d = np.asarray(data["d"], dtype=np.float64)
    diagonal = low * d[:, None]
    epsilon = np.asarray(data["epsilon"], dtype=np.float64)
    u = np.asarray(data["u"], dtype=np.float64)
    return diagonal, epsilon, u


def check_accuracy_batch(seed: int, tier: int) -> dict:
    """Build the S25 fixture and compare our solver with its mpmath reference."""
    rng = np.random.default_rng(seed)
    data, reference = S25.fixture(rng, tier)
    diagonal, epsilon, u = fixture_arrays(data)

    expected = np.asarray(reference(), dtype=np.float64)
    got = np.asarray(logdet_rankone_delta(diagonal, epsilon, u), dtype=np.float64)

    if got.shape != expected.shape:
        raise AssertionError(f"seed {seed} tier {tier}: shape {got.shape} != {expected.shape}")

    re = rel_errors(got, expected)
    max_rel = float(re.max())
    mean_rel = float(re.mean())
    worst = int(np.argmax(re))

    sign_mismatches = int(np.sum(np.sign(got) != np.sign(expected)))
    order_mismatches = 0
    nonzero = np.abs(expected) > 0.0
    if np.any(nonzero):
        order_mismatches = int(
            np.sum(
                np.abs(np.log10(np.abs(got[nonzero])))
                - np.abs(np.log10(np.abs(expected[nonzero]))) > 0.5
            )
        )

    # The critical regime called out in the statement: deltas at the scale of
    # a few float64 ulps of the baseline (~1e-16 .. 1e-12 here).
    tiny_mask = np.abs(expected) < 1e-12
    tiny_max_rel = float(re[tiny_mask].max()) if np.any(tiny_mask) else 0.0
    tiny_count = int(tiny_mask.sum())

    ok = (
        max_rel <= ACCURACY_TOLERANCE
        and sign_mismatches == 0
        and order_mismatches == 0
        and tiny_max_rel <= ACCURACY_TOLERANCE
    )
    result = {
        "seed": seed,
        "tier": tier,
        "n_groups": int(expected.size),
        "max_relative_error": max_rel,
        "mean_relative_error": mean_rel,
        "worst_index": worst,
        "worst_got": float(got[worst]),
        "worst_reference": float(expected[worst]),
        "min_delta": float(expected.min()),
        "max_delta": float(expected.max()),
        "sign_mismatches": sign_mismatches,
        "order_of_magnitude_mismatches": order_mismatches,
        "near_mantissa_count": tiny_count,
        "near_mantissa_max_relative_error": tiny_max_rel,
        "accuracy_tolerance": ACCURACY_TOLERANCE,
        "pass": bool(ok),
    }
    observations.setdefault("accuracy_batches", []).append(result)
    print(
        f"[accuracy] seed={seed:<5} tier={tier} n={expected.size:<4} "
        f"max_rel={max_rel:.3e} mean_rel={mean_rel:.3e} "
        f"tiny_max_rel={tiny_max_rel:.3e} (n_tiny={tiny_count}) "
        f"sign_bad={sign_mismatches} order_bad={order_mismatches} -> {'PASS' if ok else 'FAIL'}"
    )
    if not ok:
        failures.append(
            f"accuracy check failed for seed={seed} tier={tier}: {result}"
        )
    return result


def run_naive_diagnostic(seed: int = 17) -> dict:
    """Show that naive float64 log-det subtraction loses the tiny signal."""
    rng = np.random.default_rng(seed)
    data, reference = S25.fixture(rng, 1)
    diagonal, epsilon, u = fixture_arrays(data)
    expected = np.asarray(reference(), dtype=np.float64)

    naive = np.empty(diagonal.shape[0], dtype=np.float64)
    for i in range(diagonal.shape[0]):
        d_mat = np.diag(diagonal[i])
        perturbed = d_mat + epsilon[i] * np.outer(u[i], u[i])
        naive[i] = np.linalg.slogdet(perturbed)[1] - np.linalg.slogdet(d_mat)[1]

    re = rel_errors(naive, expected)
    diag = {
        "naive_max_relative_error": float(re.max()),
        "naive_fraction_over_tolerance": float(np.mean(re > ACCURACY_TOLERANCE)),
        "naive_wrong_sign_count": int(np.sum(np.sign(naive) != np.sign(expected))),
        "naive_exact_zero_count": int(np.sum(naive == 0.0)),
        "our_max_relative_error": float(
            rel_errors(logdet_rankone_delta(diagonal, epsilon, u), expected).max()
        ),
    }
    observations["naive_diagnostic"] = diag
    print(
        f"[diagnostic] naive slogdet subtraction on seed={seed}: "
        f"max_rel={diag['naive_max_relative_error']:.3e}, "
        f"fraction>1e-10={diag['naive_fraction_over_tolerance']:.3f}, "
        f"wrong_sign={diag['naive_wrong_sign_count']}, exact_zero="
        f"{diag['naive_exact_zero_count']}; our max_rel="
        f"{diag['our_max_relative_error']:.3e}"
    )
    return diag


def run_baseline_subprocess() -> dict:
    """Run the published S25.py entry point exactly as released."""
    cmd = [sys.executable, str(ROOT / "S25.py"), "1", "17", "--repeats", "3"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, cwd=str(ROOT))
    if proc.returncode != 0:
        failures.append(f"S25.py subprocess failed ({proc.returncode}): {proc.stderr[-500:]}")
        print(f"[baseline] S25.py subprocess FAILED:\n{proc.stderr[-1000:]}")
        return {"returncode": proc.returncode}
    line = proc.stdout.strip().splitlines()[-1]
    payload = json.loads(line)
    baseline_ms = float(payload["reference_ms"])
    info = {
        "command": " ".join(cmd),
        "returncode": proc.returncode,
        "published_reference_ms_median_of_3": baseline_ms,
        "reported_shape": payload.get("shape"),
    }
    observations["published_baseline"] = info
    print(
        f"[baseline] S25.py 1 17 --repeats 3 -> published reference_ms="
        f"{baseline_ms:.3f} ms (shape {payload.get('shape')})"
    )
    return info


def run_timing_gate() -> dict:
    """Measure our batch and an in-process high-precision baseline on one data set."""
    rng = np.random.default_rng(17)
    data, reference = S25.fixture(rng, 1)
    diagonal, epsilon, u = fixture_arrays(data)

    solver_ms, solver_samples = time_median_ms(
        lambda: logdet_rankone_delta(diagonal, epsilon, u), repeats=101
    )
    baseline_ms, baseline_samples = time_median_ms(reference, repeats=5)

    speedup = baseline_ms / solver_ms
    required_max_solver_ms = baseline_ms / SPEEDUP_REQUIRED
    ok = solver_ms <= required_max_solver_ms and speedup >= SPEEDUP_REQUIRED

    # Direct cross-check against the number the published S25.py entry point
    # reports as ``reference_ms`` on this same machine.
    published_ms = observations.get("published_baseline", {}).get(
        "published_reference_ms_median_of_3"
    )
    published_ok = True
    published_speedup = None
    published_cap = None
    if published_ms is not None:
        published_speedup = published_ms / solver_ms
        published_cap = published_ms / SPEEDUP_REQUIRED
        published_ok = solver_ms <= published_cap and published_speedup >= SPEEDUP_REQUIRED
        ok = ok and published_ok

    timing = {
        "batch_groups": int(diagonal.shape[0]),
        "solver_median_ms": solver_ms,
        "solver_best_ms": float(min(solver_samples)),
        "solver_repeats": len(solver_samples),
        "high_precision_baseline_median_ms": baseline_ms,
        "baseline_repeats": len(baseline_samples),
        "speedup_x": speedup,
        "required_speedup_x": SPEEDUP_REQUIRED,
        "allowed_solver_ms_at_1_20": required_max_solver_ms,
        "published_s25_reference_ms": published_ms,
        "published_s25_speedup_x": published_speedup,
        "published_s25_allowed_solver_ms": published_cap,
        "pass": bool(ok),
    }
    observations["timing"] = timing
    pub_text = ""
    if published_ms is not None:
        pub_text = (
            f" | published S25 reference_ms={published_ms:.3f} -> speedup="
            f"{published_speedup:,.1f}x, cap {published_cap:.3f} ms"
        )
    print(
        f"[timing] solver median={solver_ms:.6f} ms (best {timing['solver_best_ms']:.6f} ms) | "
        f"in-process mpmath baseline={baseline_ms:.3f} ms -> speedup={speedup:,.1f}x "
        f"(need >= {SPEEDUP_REQUIRED:.0f}x, cap {required_max_solver_ms:.3f} ms)"
        f"{pub_text} -> {'PASS' if ok else 'FAIL'}"
    )
    if not ok:
        failures.append(
            f"timing gate failed: solver {solver_ms:.6f} ms vs caps "
            f"{required_max_solver_ms:.3f} ms (in-process) and "
            f"{published_cap if published_cap is not None else float('nan'):.3f} ms (published)"
        )
    return timing


def main() -> int:
    print("=" * 78)
    print("S25 verification: log-determinant difference, rank-one tiny perturbation")
    print("=" * 78)
    print(
        f"python={observations['python']} numpy={observations.get('numpy')} "
        f"scipy={observations.get('scipy')} mpmath={observations.get('mpmath')} "
        f"platform={observations['platform']}"
    )
    print(f"workspace={ROOT}")
    print("-" * 78)

    # 1) Unit / boundary test suite.
    print("[tests] running test_s25_solver ...")
    suite = test_s25_solver.run_all(verbose=True)
    observations["unit_tests"] = {
        "total": suite["total"],
        "passed": suite["passed"],
        "failed": len(suite["failures"]),
    }
    if suite["failures"]:
        for name, tb in suite["failures"]:
            failures.append(f"unit test failed: {name}")
            print(tb)

    # 2) Published baseline subprocess (also proves S25.py material still runs).
    print("-" * 78)
    run_baseline_subprocess()

    # 3) Accuracy vs the 66-digit S25 reference across seeds and tiers.
    print("-" * 78)
    for seed, tier in [(17, 1), (7, 1), (101, 1), (17, 0)]:
        try:
            check_accuracy_batch(seed, tier)
        except Exception:  # noqa: BLE001
            failures.append(f"accuracy harness crashed for seed={seed} tier={tier}")
            print(traceback.format_exc())

    # 4) Naive-method boundary diagnostic.
    print("-" * 78)
    try:
        run_naive_diagnostic()
    except Exception:  # noqa: BLE001
        failures.append("naive diagnostic crashed")
        print(traceback.format_exc())

    # 5) Timing / speed gate.
    print("-" * 78)
    try:
        run_timing_gate()
    except Exception:  # noqa: BLE001
        failures.append("timing harness crashed")
        print(traceback.format_exc())

    # Final verdict.
    print("=" * 78)
    ok = not failures
    report = {
        "ok": ok,
        "accuracy_tolerance": ACCURACY_TOLERANCE,
        "speedup_required": SPEEDUP_REQUIRED,
        "failures": failures,
        "observations": observations,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    summary = {
        "ok": ok,
        "accuracy_tolerance": ACCURACY_TOLERANCE,
        "speedup_required": SPEEDUP_REQUIRED,
        "worst_max_relative_error": max(
            b["max_relative_error"] for b in observations.get("accuracy_batches", [])
        ) if observations.get("accuracy_batches") else None,
        "worst_near_mantissa_max_rel": max(
            b["near_mantissa_max_relative_error"]
            for b in observations.get("accuracy_batches", [])
            if b["near_mantissa_count"] > 0
        ) if any(b["near_mantissa_count"] for b in observations.get("accuracy_batches", [])) else None,
        "solver_median_ms": observations.get("timing", {}).get("solver_median_ms"),
        "baseline_median_ms": observations.get("timing", {}).get(
            "high_precision_baseline_median_ms"
        ),
        "published_baseline_reference_ms": observations.get("published_baseline", {}).get(
            "published_reference_ms_median_of_3"
        ),
        "speedup_x": observations.get("timing", {}).get("speedup_x"),
        "published_speedup_x": observations.get("timing", {}).get("published_s25_speedup_x"),
        "unit_tests": observations.get("unit_tests"),
        "failures": failures,
        "report_file": str(REPORT_PATH),
    }
    if ok:
        print("VERDICT: PASS — accuracy <= 1e-10 and batch time <= baseline/20.")
        exit_code = 0
    else:
        print("VERDICT: FAIL")
        for item in failures:
            print(f"  - {item}")
        print(f"Full report written to {REPORT_PATH}")
        exit_code = 1
    # Machine-parseable observation record as the final stdout line.
    print("VERIFY_RESULT_JSON " + json.dumps(summary, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
