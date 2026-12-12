#!/usr/bin/env python3
"""Local verification entry for the S27 sequential gated-evidence task.

Run exactly as the task specifies::

    /usr/local/bin/python3 verify.py

It exercises the project implementation ``solution.py`` against the
published 70-digit ``Decimal`` reference in ``S27.py`` (kept unchanged as
the public reference material), adds hand-built boundary / trap cases with
an independent 80-digit Decimal oracle, smoke-tests the ``solution.py`` CLI,
and measures the single-threaded speed of the implementation against the
same-machine exact benchmark.

Stdout is a single JSON observation document.  The process exits non-zero
if any functional or performance assertion fails.
"""

from __future__ import annotations

import os

# --- Force a single-threaded numerical stack BEFORE importing numpy -------
for _var in (
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(_var, "1")
del _var

import hashlib
import json
import math
import platform
import subprocess
import sys
import time
import traceback
from decimal import Decimal, localcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import solution  # noqa: E402
import S27  # noqa: E402  (published reference material, read-only)

# The task threshold: 10 * 2**-16, bit-identical to S27's `bound`.
BOUND = 10.0 * math.ldexp(1.0, -solution.SCALE_BITS)

# Deterministic seed sweep (includes the published default seed 17).
SWEEP_SEEDS = [
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
    17, 42, 100, 123, 256, 999, 2024, 20261212, 314159, 271828,
]

checks: list[dict] = []
failures: list[str] = []


def _json_default(obj):
    """JSON fallback for NumPy scalars/arrays that may appear in observations."""
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (set, tuple)):
        return list(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def record(section: str, name: str, ok: bool, detail: str = "", observed=None) -> bool:
    entry = {
        "section": section,
        "name": name,
        "ok": bool(ok),
        "detail": detail,
    }
    if observed is not None:
        entry["observed"] = observed
    checks.append(entry)
    if not ok:
        failures.append(f"[{section}] {name}: {detail}")
    return bool(ok)


# ---------------------------------------------------------------------------
# Independent exact oracles used by the edge-case suite
# ---------------------------------------------------------------------------

def decimal_oracle(a, bound, checkpoints, prec: int = 100) -> list[bool]:
    """Exact-in-spirit Decimal accumulation of the binary64 inputs.

    ``Decimal.from_float`` preserves the exact binary64 value; with enough
    precision the sequential sum is exact (no rounding).  Comparison is
    against the exact Decimal threshold coefficient.
    """
    cp_list = [int(p) for p in checkpoints]
    wanted = set(cp_list)
    answers: dict[int, bool] = {}
    with localcontext() as ctx:
        ctx.prec = prec
        total = Decimal(0)
        bound_dec = Decimal.from_float(float(bound))
        for i, x in enumerate(a):
            total += Decimal.from_float(float(x))
            if i in wanted:
                answers[i] = total >= bound_dec
    return [answers[p] for p in cp_list]


def naive_float_gates(a, bound, checkpoints) -> list[bool]:
    """The unsafe baseline: ordinary float64 cumulative sum."""
    csum = np.cumsum(np.asarray(a, dtype=np.float64))
    return [bool(csum[int(p)] >= float(bound)) for p in checkpoints]


def median_sample(fn, repeats: int) -> dict:
    fn()  # warm-up / JIT-free first touch
    samples_ms: list[float] = []
    for _ in range(repeats):
        t0 = time.perf_counter_ns()
        fn()
        samples_ms.append((time.perf_counter_ns() - t0) / 1e6)
    ordered = sorted(samples_ms)
    return {
        "repeats": repeats,
        "median_ms": ordered[len(ordered) // 2],
        "min_ms": ordered[0],
        "mean_ms": sum(samples_ms) / len(samples_ms),
    }


# ---------------------------------------------------------------------------
# Test sections
# ---------------------------------------------------------------------------

def test_reference_material() -> None:
    s27_path = ROOT / "S27.py"
    sha = hashlib.sha256(s27_path.read_bytes()).hexdigest()
    record("reference", "S27.py present and importable", s27_path.is_file(),
           f"path={s27_path}", observed={"sha256": sha})
    g, ref = S27.fixture(np.random.default_rng(17), 1)
    out = ref()
    record(
        "reference", "published S27 reference runs (tier=1 seed=17)",
        isinstance(out, list) and len(out) == 3000,
        f"checkpoints={len(out)} true_count={sum(out)}",
        observed={"checkpoints": len(out), "true_count": sum(out),
                  "first12": out[:12]},
    )


def test_differential_sweep() -> dict:
    total_cp = 0
    mismatches = []
    route_mismatches = []
    for tier in (0, 1, 2):
        for seed in SWEEP_SEEDS:
            g, ref = S27.fixture(np.random.default_rng(seed), tier)
            a, bound, probes = g["a"], g["bound"], g["probes"]
            expected = ref()
            total_cp += len(expected)

            got_fast = solution.gate_checkpoints(a, bound, probes)
            if got_fast != expected:
                mismatches.append({"tier": tier, "seed": seed})

            got_scalar = solution.gate_checkpoints_scalar(a, bound, probes)
            if got_scalar != expected:
                route_mismatches.append({"tier": tier, "seed": seed})

            # White-box check of the actual hot route for the big fixtures.
            if tier >= 1:
                coef64 = solution._scale16_int64_coefficients(a)
                bcoef = solution._scale16_bound_coefficient(bound)
                hot = solution._gates_canonical_groups(
                    coef64, bcoef, np.asarray(probes), 4, 2
                )
                if hot != expected:
                    route_mismatches.append({"tier": tier, "seed": seed,
                                             "route": "canonical_groups"})

            # Determinism of the public entry.
            if solution.gate_checkpoints(a, bound, probes) != got_fast:
                mismatches.append({"tier": tier, "seed": seed, "reason": "nondeterministic"})

    ok = not mismatches and not route_mismatches
    record(
        "differential",
        f"solution vs S27 Decimal reference across tiers {[0,1,2]} and {len(SWEEP_SEEDS)} seeds",
        ok,
        f"compared {total_cp} checkpoints; public mismatches={mismatches[:5]}; "
        f"scalar/hot-route mismatches={route_mismatches[:5]}",
        observed={"tiers": [0, 1, 2], "seeds": SWEEP_SEEDS,
                  "checkpoints_compared": total_cp,
                  "public_mismatches": mismatches,
                  "route_mismatches": route_mismatches},
    )
    return {"checkpoints_compared": total_cp,
            "public_mismatches": len(mismatches),
            "route_mismatches": len(route_mismatches)}


def test_edge_cases() -> list[dict]:
    observations = []
    u16 = 2.0 ** -16

    def case(name, a, bound, cp, expected_extra=None, prec=100):
        a_arr = np.asarray(a, dtype=np.float64)
        got = solution.gate_checkpoints(a_arr, bound, np.asarray(cp))
        got_scalar = solution.gate_checkpoints_scalar(a_arr, bound, np.asarray(cp))
        oracle = decimal_oracle(a_arr, bound, cp, prec=prec)
        ok = got == oracle and got_scalar == oracle
        detail = f"got={got} scalar={got_scalar} decimal={oracle}"
        if expected_extra is not None:
            ok = ok and got == expected_extra
            detail += f" hand_expected={expected_extra}"
        record("edge", name, ok, detail,
               observed={"got": got, "scalar": got_scalar, "decimal": oracle})
        observations.append({"name": name, "ok": ok, "got": got, "oracle": oracle})
        return got

    # 1. Exactly on the threshold grid: equality must gate True (>=).
    case("threshold equality at 10*2^-16",
         [0.0, 10 * u16, 0.0], BOUND, [2], [True])
    # 2. One grid unit below.
    case("one unit below threshold",
         [0.0, 9 * u16, 0.0], BOUND, [2], [False])
    # 3. The signature trap: paired 2**42 pulses around an exact threshold
    #    tiny increment.  Exact answer True; naive float accumulation loses
    #    the tiny term and answers False.
    trap = [2.0 ** 42, 10 * u16, -(2.0 ** 42)]
    trap_exact = case("huge pulse pair with exact-threshold residue",
                      trap, BOUND, [2], [True])
    trap_naive = naive_float_gates(trap, BOUND, [2])
    record("edge", "naive float cumsum demonstrably fails the pulse trap",
           trap_naive == [False] and trap_exact == [True],
           f"naive_float={trap_naive} exact={trap_exact}; "
           "the exact integer path is required by the task",
           observed={"naive_float": trap_naive, "exact": trap_exact})
    # 4. Same trap just below threshold.
    case("huge pulse pair below threshold",
         [2.0 ** 42, 9 * u16, -(2.0 ** 42)], BOUND, [2], [False])
    # 5. Ten pulse cycles whose tiny offset-1 residues walk to exactly the
    #    threshold at the tenth checkpoint (False x9 then True).
    n_groups = 10
    walk = np.zeros(4 * n_groups, dtype=np.float64)
    walk[::4] = 2.0 ** 42
    walk[2::4] = -(2.0 ** 42)
    walk[1::4] = 1.0 * u16
    walk_cp = list(range(2, 4 * n_groups, 4))
    walk_expected = [False] * 9 + [True]
    case("ten pulse cycles cumulative walk crosses exactly at checkpoint 10",
         walk, BOUND, walk_cp, walk_expected)
    # 6. Finer binary grid 2**-20: BOUND == 160 * 2**-20.
    u20 = 2.0 ** -20
    case("finer 2^-20 grid exactly equal (160 units)",
         [0.0, 160 * u20, 0.0], BOUND, [2], [True])
    case("finer 2^-20 grid one unit below (159)",
         [0.0, 159 * u20, 0.0], BOUND, [2], [False])
    # 7. Arbitrary binary64 fractions that are not on the 2**-16 grid.
    weird = [0.1, 0.2, 0.3, -0.25]
    case("arbitrary binary64 fractions vs Decimal oracle",
         weird, 0.5, [2, 3])
    # 8. Extreme magnitudes force the arbitrary-precision fallback.
    big_cancel = [1e300, 0.0, -1e300]
    case("1e300 pulse cancellation at bound 0 (equality)",
         big_cancel, 0.0, [2], [True], prec=400)
    case("1e300 cancellation stays below bound 1",
         big_cancel, 1.0, [2], [False], prec=400)
    case("extreme huge plus tiny separated scales",
         [1e300, 1e-300, -1e300], 1e-300, [2], [True], prec=900)
    # 9. Empty / too-short sequences.
    record("edge", "empty sequence returns []",
           solution.gate_checkpoints([]) == [], "got []")
    record("edge", "length-2 sequence has no checkpoint",
           solution.gate_checkpoints([u16, u16]) == [], "got []")
    case("length-3 sequence reaches checkpoint index 2",
         [u16, u16, u16], 3 * u16, [2], [True])
    # 10. Input container types agree.
    rng = np.random.default_rng(17)
    g0, _ = S27.fixture(rng, 0)
    a0, b0, cp0 = g0["a"], g0["bound"], g0["probes"]
    base = solution.gate_checkpoints(a0, b0, cp0)
    as_list = solution.gate_checkpoints(a0.tolist(), b0, cp0.tolist())
    as_tuple = solution.gate_checkpoints(tuple(float(x) for x in a0), b0, tuple(cp0.tolist()))
    as_f32 = solution.gate_checkpoints(a0.astype(np.float32), b0, cp0)
    record("edge", "list/tuple/numpy(float32->float64) inputs agree",
           as_list == base and as_tuple == base and len(as_f32) == len(base),
           f"list_match={as_list == base} tuple_match={as_tuple == base} "
           f"f32_len={len(as_f32)} f32_first={as_f32[:3]}",
           observed={"base_first": base[:5]})
    # 11. Unsorted / duplicated explicit checkpoints preserve order.
    mixed_cp = [38, 2, 38]
    mixed_got = solution.gate_checkpoints(walk, BOUND, mixed_cp)
    mixed_scalar = solution.gate_checkpoints_scalar(walk, BOUND, mixed_cp)
    mixed_oracle = decimal_oracle(walk, BOUND, mixed_cp)
    record("edge", "unsorted/duplicated checkpoints preserve requested order",
           mixed_got == [True, False, True] == mixed_scalar == mixed_oracle,
           f"got={mixed_got} scalar={mixed_scalar} decimal={mixed_oracle}")
    # 12. Non-default group geometry (groups of 3, checkpoint after 2nd).
    g3 = np.array([4 * u16, 6 * u16, 0.0, 0.0, 3 * u16, 0.0])
    g3_got = solution.gate_checkpoints(g3, BOUND, group_size=3, check_at=1)
    g3_oracle = decimal_oracle(g3, BOUND, [1, 4])
    record("edge", "custom group_size=3/check_at=1 fast route exact",
           g3_got == [True, True] == g3_oracle,
           f"got={g3_got} oracle={g3_oracle}")
    # 13. NaN/inf are rejected loudly rather than silently wrong.
    rejected = False
    try:
        solution.gate_checkpoints([1.0, np.inf, 0.0], BOUND, [2])
    except ValueError:
        rejected = True
    record("edge", "non-finite increments raise ValueError", rejected,
           f"rejected={rejected}")

    # 14. How often the unsafe float baseline disagrees on the real sweep.
    naive_mismatch_seeds = []
    for seed in SWEEP_SEEDS:
        g, ref = S27.fixture(np.random.default_rng(seed), 1)
        a, bound, probes = g["a"], g["bound"], g["probes"]
        exact = ref()
        naive = naive_float_gates(a, bound, probes)
        if naive != exact:
            naive_mismatch_seeds.append(seed)
    record("edge", "float64 cumsum baseline mismatches exact reference on sweep",
           len(naive_mismatch_seeds) > 0,
           f"seeds with naive-float disagreements: {naive_mismatch_seeds}",
           observed={"naive_mismatch_seeds": naive_mismatch_seeds,
                     "count": len(naive_mismatch_seeds)})
    return observations


def test_cli_smoke() -> dict:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "solution.py"), "0", "17"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=90,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    ok = proc.returncode == 0
    parsed = None
    detail = proc.stderr[-500:] if proc.returncode != 0 else ""
    if ok:
        try:
            parsed = json.loads(proc.stdout.strip().splitlines()[-1])
            g, _ = S27.fixture(np.random.default_rng(17), 0)
            expected = solution.gate_checkpoints(g["a"], g["bound"], g["probes"])
            ok = (
                parsed.get("shape") == [12]
                and parsed.get("values") == expected[:12]
                and "reference_ms" in parsed
            )
            detail = f"shape={parsed.get('shape')} values_match={parsed.get('values') == expected[:12]} " \
                     f"median_ms={parsed.get('reference_ms'):.4f}"
        except Exception as exc:  # noqa: BLE001
            ok = False
            detail = f"CLI JSON parse/check failed: {exc}; stdout={proc.stdout[-300:]}"
    record("cli", "`python3 solution.py 0 17` emits matching JSON", ok, detail,
           observed={"returncode": proc.returncode, "stdout_head": proc.stdout[:200]})
    return {"returncode": proc.returncode, "parsed": parsed}


def test_performance() -> dict:
    """The task metric: ours <= ref/5 on the same machine, single thread."""
    perf_rows = []
    all_rounds_pass = True

    # The task's 1/5 metric is stated for the 12 000-item pulse workload
    # (S27 tier=1).  Tier=0 is the 50-item correctness smoke fixture; its
    # exact reference is only ~tens of microseconds, so fixed dispatch
    # overhead makes a 5x ratio meaningless there -- it is timed and
    # reported as an observation but not gated.
    scenarios = [
        {"tier": 1, "seed": 17, "ref_repeats": 21, "ours_repeats": 301,
         "rounds": 2, "gate_5x": True},
        {"tier": 0, "seed": 17, "ref_repeats": 101, "ours_repeats": 1001,
         "rounds": 1, "gate_5x": False},
    ]
    for sc in scenarios:
        g, reference = S27.fixture(np.random.default_rng(sc["seed"]), sc["tier"])
        a, bound, probes = g["a"], g["bound"], g["probes"]
        expected = reference()
        ours_once = solution.gate_checkpoints(a, bound, probes)
        correctness_ok = ours_once == expected
        record("performance-correctness",
               f"tier={sc['tier']} seed={sc['seed']} timed implementation matches exact ref",
               correctness_ok,
               f"checkpoints={len(expected)}",
               observed={"true_count": sum(ours_once)})
        if not correctness_ok:
            all_rounds_pass = False
            continue

        for round_idx in range(1, sc["rounds"] + 1):
            ref_stats = median_sample(reference, sc["ref_repeats"])
            ours_stats = median_sample(
                lambda: solution.gate_checkpoints(a, bound, probes),
                sc["ours_repeats"],
            )
            speedup = ref_stats["median_ms"] / ours_stats["median_ms"]
            budget_ms = ref_stats["median_ms"] / 5.0
            gated = sc["gate_5x"]
            passes = (ours_stats["median_ms"] <= budget_ms) if gated else True
            if gated:
                all_rounds_pass = all_rounds_pass and passes
            row = {
                "tier": sc["tier"],
                "seed": sc["seed"],
                "round": round_idx,
                "gated_5x": gated,
                "required_speedup": 5.0 if gated else None,
                "ref_decimal_median_ms": ref_stats["median_ms"],
                "ref_decimal_min_ms": ref_stats["min_ms"],
                "ours_median_ms": ours_stats["median_ms"],
                "ours_min_ms": ours_stats["min_ms"],
                "ours_mean_ms": ours_stats["mean_ms"],
                "speedup_median": speedup,
                "allowed_ours_median_ms": budget_ms if gated else None,
                "passes_5x": passes if gated else None,
                "repeats": {"ref": sc["ref_repeats"], "ours": sc["ours_repeats"]},
                "single_thread_env": {
                    v: os.environ.get(v) for v in
                    ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")
                },
            }
            perf_rows.append(row)
            if gated:
                name = (f"tier={sc['tier']} seed={sc['seed']} round={round_idx}: "
                        f"speedup {speedup:.2f}x (need >= 5x)")
            else:
                name = (f"tier={sc['tier']} seed={sc['seed']} (n={len(a)} smoke): "
                        f"informational speedup {speedup:.2f}x; 5x gate applies to tier=1")
            record(
                "performance", name, passes,
                f"ref_median={ref_stats['median_ms']:.4f} ms, "
                f"ours_median={ours_stats['median_ms']:.4f} ms, "
                + (f"budget(ref/5)={budget_ms:.4f} ms, speedup={speedup:.2f}x"
                   if gated else f"(no 5x gate for the 50-item smoke tier) speedup={speedup:.2f}x"),
                observed=row,
            )

    return {"rows": perf_rows, "all_pass": all_rounds_pass}


def main() -> int:
    started = time.perf_counter()
    report: dict = {
        "task": "S27 sequential gated evidence checkpoints",
        "entry": "/usr/local/bin/python3 verify.py",
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "cwd": os.getcwd(),
        "root": str(ROOT),
        "threshold": BOUND,
        "threshold_coefficient_on_2p16_grid": 10,
        "checks": checks,
    }
    exit_code = 0
    try:
        test_reference_material()
        diff_summary = test_differential_sweep()
        edge_obs = test_edge_cases()
        cli_summary = test_cli_smoke()
        perf_summary = test_performance()

        functional_ok = all(c["ok"] for c in checks if c["section"] != "performance")
        # Performance checks are part of `checks`; the task metric gates the
        # overall verdict together with all functional/edge/CLI checks.
        overall_ok = all(c["ok"] for c in checks)
        report["summary"] = {
            "total_checks": len(checks),
            "passed_checks": sum(1 for c in checks if c["ok"]),
            "failed_checks": len(failures),
            "functional_checks_all_pass": functional_ok,
            "differential": diff_summary,
            "edge_case_count": len(edge_obs),
            "cli": {"returncode": cli_summary["returncode"]},
            "performance": perf_summary["rows"],
            "performance_all_pass": perf_summary["all_pass"],
            "elapsed_s": round(time.perf_counter() - started, 3),
        }
        report["status"] = "pass" if overall_ok else "fail"
        if not overall_ok:
            exit_code = 1
            report["failures"] = failures
    except Exception as exc:  # noqa: BLE001
        exit_code = 1
        report["status"] = "error"
        report["error"] = f"{type(exc).__name__}: {exc}"
        report["traceback"] = traceback.format_exc()
        report["summary"] = {
            "total_checks": len(checks),
            "passed_checks": sum(1 for c in checks if c["ok"]),
            "failed_checks": len(failures) + 1,
            "failures": failures,
            "elapsed_s": round(time.perf_counter() - started, 3),
        }

    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False,
                     default=_json_default))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
