#!/usr/local/bin/python3
"""Local verification entry for the B17 batched transport scoring task.

Run exactly as the task requires::

    /usr/local/bin/python3 verify.py

It (1) runs the project test suite in ``test_transport_batch.py``,
(2) cross-checks the batched implementation against the published
``B17.py`` reference both in-process and through the B17 command line,
across several seeds/tiers and synthetic zero-margin cases, and
(3) measures the whole 270x30 batch against the same-machine per-matrix
reference and enforces the <= 1/4 time budget.

All observed values are printed and a final JSON report is emitted on a
line prefixed with ``VERIFY_REPORT ``.  The process exits non-zero if any
check or the performance gate fails.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from time import perf_counter_ns

import torch

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Importing B17 pins torch to a single thread exactly as the published
# reference process does; re-assert it for the benchmark below.
import B17  # noqa: E402
from transport_batch import (  # noqa: E402
    batch_sinkhorn_states,
    batch_transport_scores,
    sequential_reference_scores,
)
from test_transport_batch import max_errors, make_sparse_batch  # noqa: E402

torch.set_num_threads(1)

ABS_TOL = 1e-8
REL_TOL = 1e-8
SPEED_BUDGET_DIVISOR = 4.0  # batch time must be <= reference / 4
TIMING_REPEATS = 9
TIMING_WARMUP = 2

failures: list[str] = []
observations: dict = {"checks": [], "timing": {}}


def record_check(name: str, ok: bool, **metrics) -> bool:
    row = {"name": name, "passed": bool(ok), **metrics}
    observations["checks"].append(row)
    flag = "PASS" if ok else "FAIL"
    detail = " ".join(f"{k}={v:.6e}" if isinstance(v, float) else f"{k}={v}"
                      for k, v in metrics.items())
    print(f"[{flag}] {name}: {detail}")
    if not ok:
        failures.append(name)
    return ok


def run_unit_suite() -> dict:
    print("\n=== 1. project test suite (test_transport_batch.py) ===")
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT), pattern="test_transport_batch.py",
                           top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(suite)
    info = {
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "successful": result.wasSuccessful(),
    }
    print(f"unit suite: {info}")
    if not result.wasSuccessful():
        failures.append("unit test suite")
    observations["unit_suite"] = info
    return info


def check_canonical_fixtures() -> None:
    print("\n=== 2. cross-check against B17.fixture reference closures ===")
    cases = [
        ("seed=17 tier=1 (published 270x30)", 17, 1),
        ("seed=1 tier=1 (270x30)", 1, 1),
        ("seed=42 tier=1 (270x30)", 42, 1),
        ("seed=17 tier=0 (7x7)", 17, 0),
        ("seed=31337 tier=0 (7x7)", 31337, 0),
    ]
    for name, seed, tier in cases:
        data, reference = B17.fixture(seed, tier)
        C, A, B = data["C"], data["A"], data["B"]
        expected = reference()
        got = batch_transport_scores(C, A, B)
        max_abs, max_rel = max_errors(got, expected)
        ok = max_abs <= ABS_TOL and max_rel <= REL_TOL
        record_check(
            name, ok,
            n=int(C.shape[0]), m=int(C.shape[1]),
            max_abs_error=max_abs, max_rel_error=max_rel,
            abs_limit=ABS_TOL, rel_limit=REL_TOL,
        )


def check_cli_end_to_end() -> None:
    print("\n=== 3. end-to-end check of published B17.py CLI output ===")
    cmd = [sys.executable, str(ROOT / "B17.py"), "1", "17", "--all"]
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True,
                              text=True, timeout=240)
    except Exception as exc:  # pragma: no cover - environment failure
        record_check("B17.py CLI subprocess", False, error=repr(exc))
        return
    if proc.returncode != 0:
        record_check("B17.py CLI subprocess", False,
                     returncode=proc.returncode, stderr=proc.stderr[-500:])
        return
    try:
        cli_report = json.loads(proc.stdout.strip().splitlines()[-1])
        cli_values = torch.tensor(cli_report["values"], dtype=torch.float64)
    except Exception as exc:
        record_check("B17.py CLI JSON parse", False, error=repr(exc),
                     stdout_tail=proc.stdout[-500:])
        return

    data, _ = B17.fixture(17, 1)
    got = batch_transport_scores(data["C"], data["A"], data["B"])
    max_abs, max_rel = max_errors(got, cli_values)
    ok = max_abs <= ABS_TOL and max_rel <= REL_TOL and got.numel() == len(cli_values)
    observations["cli_crosscheck"] = {
        "command": " ".join(cmd),
        "cli_shape": cli_report.get("shape"),
        "cli_reference_ms_reported": cli_report.get("reference_ms"),
        "max_abs_error_vs_cli": max_abs,
        "max_rel_error_vs_cli": max_rel,
        "our_first12": got[:12].tolist(),
        "cli_first12": cli_values[:12].tolist(),
    }
    record_check("B17.py 1 17 --all values vs batch", ok,
                 values=len(cli_values), max_abs_error=max_abs,
                 max_rel_error=max_rel,
                 cli_reference_ms=float(cli_report.get("reference_ms", -1)))


def check_zero_mass_and_edges() -> None:
    print("\n=== 4. zero-share / boundary semantics ===")
    # Dense-ish random margins with many exact zeros, several seeds.
    worst_abs = worst_rel = 0.0
    zero_ok_all = True
    zero_positions = 0
    for seed in (11, 22, 33):
        C, A, B = make_sparse_batch(seed, n=24, m=12, zero_threshold=0.42)
        expected = sequential_reference_scores(C, A, B)
        got = batch_transport_scores(C, A, B)
        ma, mr = max_errors(got, expected)
        worst_abs = max(worst_abs, ma)
        worst_rel = max(worst_rel, mr)
        a, u, v = batch_sinkhorn_states(C, A, B)
        zero_ok = bool((u[A == 0] == 0).all() and (v[B == 0] == 0).all())
        zero_ok_all &= zero_ok
        zero_positions += int((A == 0).sum()) + int((B == 0).sum())
        if not zero_ok:
            failures.append(f"zero masks seed={seed}")
    record_check("sparse zero-margin batches match oracle",
                worst_abs <= ABS_TOL and worst_rel <= REL_TOL,
                max_abs_error=worst_abs, max_rel_error=worst_rel)
    record_check("zero marginal entries stay exactly zero in u/v (no mass)",
                 zero_ok_all, zero_margin_positions_checked=zero_positions)

    # Exact zero-score boundary: 1x1 zero cost.
    C0 = torch.zeros((1, 1, 1), dtype=torch.float64)
    M1 = torch.ones((1, 1), dtype=torch.float64)
    s0 = batch_transport_scores(C0, M1, M1)
    ok0 = float(s0.item()) == 0.0
    record_check("1x1 zero-cost score is exactly 0", ok0, score=float(s0.item()))

    # Fixed round counts other than 28 must follow the same recurrence.
    C, A, B = make_sparse_batch(404, n=3, m=5, zero_threshold=0.3)
    round_ok = True
    round_metrics = {}
    for r in (0, 1, 28, 60):
        g = batch_transport_scores(C, A, B, rounds=r)
        e = sequential_reference_scores(C, A, B, rounds=r)
        ma, mr = max_errors(g, e)
        round_metrics[f"rounds_{r}_max_abs"] = ma
        round_metrics[f"rounds_{r}_max_rel"] = mr
        round_ok &= ma <= ABS_TOL and mr <= REL_TOL
    record_check("rounds parameter (0/1/28/60) matches oracle", round_ok,
                 **round_metrics)


def check_timing() -> None:
    print("\n=== 5. performance gate: 270x30 mixed batch vs per-item reference ===")
    data, reference = B17.fixture(17, 1)
    C, A, B = data["C"], data["A"], data["B"]

    # Alternate order across measured repeats to balance drift; each call is
    # timed individually with the same torch thread setting.
    ref_runs: list[float] = []
    batch_runs: list[float] = []
    for _ in range(TIMING_WARMUP):
        reference()
        batch_transport_scores(C, A, B)
    for i in range(TIMING_REPEATS):
        if i % 2 == 0:
            t0 = perf_counter_ns(); reference(); ref_runs.append((perf_counter_ns() - t0) / 1e6)
            t0 = perf_counter_ns(); batch_transport_scores(C, A, B); batch_runs.append((perf_counter_ns() - t0) / 1e6)
        else:
            t0 = perf_counter_ns(); batch_transport_scores(C, A, B); batch_runs.append((perf_counter_ns() - t0) / 1e6)
            t0 = perf_counter_ns(); reference(); ref_runs.append((perf_counter_ns() - t0) / 1e6)

    ref_sorted = sorted(ref_runs)
    batch_sorted = sorted(batch_runs)
    ref_med = ref_sorted[len(ref_sorted) // 2]
    batch_med = batch_sorted[len(batch_sorted) // 2]
    quarter_limit = ref_med / SPEED_BUDGET_DIVISOR
    speedup = ref_med / batch_med
    ok = batch_med <= quarter_limit
    timing = {
        "case": "B17.fixture seed=17 tier=1: 270 matrices 30x30",
        "repeats": TIMING_REPEATS,
        "warmup": TIMING_WARMUP,
        "reference_per_item_loop_median_ms": ref_med,
        "batched_implementation_median_ms": batch_med,
        "reference_min_ms": ref_sorted[0],
        "batch_min_ms": batch_sorted[0],
        "reference_runs_ms": [round(x, 4) for x in ref_runs],
        "batch_runs_ms": [round(x, 4) for x in batch_runs],
        "speedup_median_ratio": speedup,
        "required_speedup_min": SPEED_BUDGET_DIVISOR,
        "batch_budget_ms_at_quarter": quarter_limit,
        "gate": "batch_median <= reference_median / 4",
        "passed": ok,
    }
    observations["timing"] = timing
    record_check("batch <= 1/4 of same-machine per-item reference", ok,
                 reference_median_ms=ref_med, batch_median_ms=batch_med,
                 speedup_x=speedup, quarter_budget_ms=quarter_limit)


def main() -> int:
    print("=" * 72)
    print("B17 transport batch verification")
    print(f"interpreter: {sys.executable} ({sys.version.split()[0]})")
    print(f"torch: {torch.__version__}  threads: {torch.get_num_threads()}")
    print(f"root: {ROOT}")
    print("=" * 72)

    run_unit_suite()
    check_canonical_fixtures()
    check_cli_end_to_end()
    check_zero_mass_and_edges()
    check_timing()

    status = "PASS" if not failures else "FAIL"
    observations["status"] = status
    observations["tolerances"] = {"abs": ABS_TOL, "rel": REL_TOL, "rounds": 28}
    print("\n" + "=" * 72)
    if failures:
        print("VERIFICATION FAILED:")
        for f in failures:
            print(f"  - {f}")
    else:
        print("ALL VERIFICATION CHECKS PASSED")
    print("Observed report (JSON):")
    report = json.dumps(observations, ensure_ascii=False, allow_nan=False, indent=2)
    print(report)
    print("VERIFY_REPORT " + json.dumps(observations, ensure_ascii=False,
                                        allow_nan=False))
    print("=" * 72)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
