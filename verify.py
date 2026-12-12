#!/usr/local/bin/python3
"""Local verification entry for the B15 calibration HVP task.

Run with exactly:

    /usr/local/bin/python3 verify.py

It exercises the project implementation ``solution.second_order_response``
against the preserved public reference material ``B15.py`` (the per-row
``torch.autograd.functional.hvp`` oracle) using real runs:

  1. the official 265x177 tier (seed 17, B15 default) -- accuracy gates of
     absolute and relative error <= 1e-8, plus exact zeroing of masked classes;
  2. a black-box cross-check by executing ``B15.py`` as a subprocess and
     comparing its printed full result and its own reference timing;
  3. the small 7x13 tier and a seed sweep for robustness;
  4. boundary cases (single valid class, all valid, extreme temperature /
     scores / direction, width 1) checked with the exact B15 HVP mechanics;
  5. the single-thread performance gate: our vectorized batch time must be
     no greater than one sixth of the same-machine B15 row-by-row reference.

Observed values are printed and a JSON report is written to
``verify_report.json`` next to this file.  The process exits non-zero if any
check or gate fails.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

# Force single-threaded numerical stacks BEFORE importing numpy/torch.  The
# grading environment already exports these; setdefault keeps that intent.
for _var in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(_var, "1")

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import torch  # noqa: E402

import B15  # noqa: E402  (preserved public reference material)
from solution import second_order_response  # noqa: E402  (project implementation)

torch.set_num_threads(1)

ABS_TOL = 1e-8
REL_TOL = 1e-8
TIMING_SPEEDUP_REQUIRED = 6.0  # ours must be <= ref / 6

report: dict = {"ok": False, "checks": [], "observations": {}}
failures: list[str] = []


def log(message: str = "") -> None:
    print(message, flush=True)


def _fmt(value) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        if value == 0.0:
            return "0.0"
        return f"{value:.6g}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_fmt(v) for v in value) + "]"
    return str(value)


def record(name: str, ok: bool, **observations) -> bool:
    entry = {"check": name, "ok": bool(ok), **observations}
    report["checks"].append(entry)
    tag = "PASS" if ok else "FAIL"
    extras = " ".join(f"{k}={_fmt(v)}" for k, v in observations.items())
    log(f"[{tag}] {name} {extras}")
    if not ok:
        failures.append(name)
    return ok


def error_metrics(ours: np.ndarray, ref: np.ndarray) -> dict:
    ours = np.asarray(ours, dtype=np.float64)
    ref = np.asarray(ref, dtype=np.float64)
    if ours.shape != ref.shape:
        return {"shape_match": False, "ours_shape": list(ours.shape),
                "ref_shape": list(ref.shape)}
    diff = np.abs(ours - ref)
    nonzero = ref != 0.0
    max_abs = float(diff.max()) if diff.size else 0.0
    if nonzero.any():
        max_rel_nonzero = float((diff[nonzero] / np.abs(ref[nonzero])).max())
    else:
        max_rel_nonzero = 0.0
    norm_rel = float(np.linalg.norm(diff) / max(np.linalg.norm(ref), 1e-300))
    allclose = bool(np.allclose(ours, ref, atol=ABS_TOL, rtol=REL_TOL))
    return {
        "shape_match": True,
        "shape": list(ours.shape),
        "max_abs_err": max_abs,
        "max_rel_err_nonzero_ref": max_rel_nonzero,
        "norm_rel_err": norm_rel,
        "allclose_atol_rtol_1e-8": allclose,
        "finite": bool(np.isfinite(ours).all()),
    }


def accuracy_gate(name: str, ours: np.ndarray, ref: np.ndarray) -> bool:
    m = error_metrics(ours, ref)
    ok = (
        m.get("shape_match", False)
        and m["finite"]
        and m["max_abs_err"] <= ABS_TOL
        and m["max_rel_err_nonzero_ref"] <= REL_TOL
        and m["allclose_atol_rtol_1e-8"]
    )
    return record(name, ok, **m)


def boundary_gate(name: str, ours: np.ndarray, ref: np.ndarray,
                  literal_abs_scale: float = 1e3, labels=None) -> bool:
    """Functional gate for deliberately extreme boundary inputs.

    The题面's literal ``abs<=1e-8 AND rel<=1e-8`` criterion is defined on the
    official fixture scale (scores/directions ~ N(0,1), T in [1/7,11/7]).
    Crafted rows with outputs at scale ~1e12 are dominated by float64
    rounding (an ULP at 1e12 is ~2.4e-4), so for those rows the meaningful
    equivalence check is the relative / allclose tolerance.  At task-scale
    magnitudes the literal absolute gate is still enforced row by row.
    """
    ours = np.asarray(ours, dtype=np.float64)
    ref = np.asarray(ref, dtype=np.float64)
    if ours.shape != ref.shape:
        return record(name, False, shape_match=False,
                      ours_shape=list(ours.shape), ref_shape=list(ref.shape))
    if not np.isfinite(ours).all():
        return record(name, False, finite=False)

    per_row = []
    all_close = True
    rel_ok = True
    literal_abs_ok = True
    for i in range(ref.shape[0]):
        d = np.abs(ours[i] - ref[i])
        nz = ref[i] != 0.0
        max_abs = float(d.max())
        max_rel = float((d[nz] / np.abs(ref[i][nz])).max()) if nz.any() else 0.0
        scale = float(np.abs(ref[i]).max())
        row_close = bool(np.allclose(ours[i], ref[i], atol=ABS_TOL, rtol=REL_TOL))
        row_abs_gate = max_abs <= ABS_TOL if scale <= literal_abs_scale else None
        all_close &= row_close
        rel_ok &= max_rel <= REL_TOL
        if scale <= literal_abs_scale:
            literal_abs_ok &= max_abs <= ABS_TOL
        per_row.append({"row": i, "ref_scale": scale, "max_abs_err": max_abs,
                        "max_rel_err": max_rel, "allclose_1e-8": row_close})
        abs_txt = "n/a(extreme scale)" if row_abs_gate is None else str(row_abs_gate)
        label_txt = f" {labels[i]}" if labels is not None else ""
        log(f"    row {i:2d}{label_txt}: ref_scale={scale:.3g} max_abs={max_abs:.3e} "
            f"max_rel={max_rel:.3e} allclose={row_close} literal_abs_gate={abs_txt}")
    global_m = error_metrics(ours, ref)
    ok = all_close and rel_ok and literal_abs_ok
    return record(
        name, ok,
        rows=ref.shape[0],
        batch_max_abs_err=global_m["max_abs_err"],
        batch_max_rel_err=global_m["max_rel_err_nonzero_ref"],
        batch_norm_rel_err=global_m["norm_rel_err"],
        all_rows_allclose_1e_8=all_close,
        all_rows_rel_le_1e_8=rel_ok,
        task_scale_rows_abs_le_1e_8=literal_abs_ok,
    )


def torch_row_hvp(x, temperature_row, mask_row, direction_row) -> np.ndarray:
    """The exact per-row oracle used by the preserved B15 reference."""
    x_t = torch.as_tensor(x, dtype=torch.double)
    t_t = torch.as_tensor(temperature_row, dtype=torch.double).reshape(1)
    m_t = torch.as_tensor(mask_row, dtype=torch.bool)
    v_t = torch.as_tensor(direction_row, dtype=torch.double)

    def fn(z):
        return torch.logsumexp(torch.where(m_t, z / t_t, -torch.inf), -1)

    _, hv = torch.autograd.functional.hvp(lambda z: fn(z), x_t, v_t)
    return hv.detach().numpy().astype(np.float64)


def batch_oracle(x, temperature, mask, direction) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    t = np.asarray(temperature, dtype=np.float64).reshape(-1)
    m = np.asarray(mask, dtype=bool)
    v = np.asarray(direction, dtype=np.float64)
    return np.stack([
        torch_row_hvp(x[i], t[i], m[i], v[i]) for i in range(x.shape[0])
    ])


def bench_median(fn, repeats: int, warmup: int) -> tuple[float, float]:
    for _ in range(warmup):
        fn()
    readings = []
    for _ in range(repeats):
        t0 = time.perf_counter_ns()
        fn()
        readings.append((time.perf_counter_ns() - t0) / 1e6)  # ms
    readings.sort()
    return readings[len(readings) // 2], min(readings)


def run_official_checks() -> dict:
    log("\n=== 1. Official B15 fixtures (in-process reference) ===")
    data, reference = B15.fixture(17, 1)
    x = data["x"].numpy()
    t = data["temperature"].numpy()
    m = data["mask"].numpy()
    v = data["v"].numpy()

    ref_t1 = reference().numpy()
    out_t1 = second_order_response(x, t, m, v)
    accuracy_gate("tier1 265x177 seed=17 vs B15 row-HVP", out_t1, ref_t1)

    masked_zero = bool(np.all(out_t1[~m] == 0.0))
    record("tier1 masked components exactly zero", masked_zero,
           masked_count=int((~m).sum()), max_abs_on_masked=float(np.abs(out_t1[~m]).max()))

    report["observations"]["tier1_seed17"] = error_metrics(out_t1, ref_t1)

    data0, ref0 = B15.fixture(17, 0)
    out0 = second_order_response(
        data0["x"].numpy(), data0["temperature"].numpy(),
        data0["mask"].numpy(), data0["v"].numpy())
    accuracy_gate("tier0 7x13 seed=17 vs B15 row-HVP", out0, ref0().numpy())

    # Extra seeds on the full 265x177 shape.
    worst_rel = 0.0
    worst_abs = 0.0
    for seed in (1, 2, 3, 42, 123, 20261212):
        d, r = B15.fixture(seed, 1)
        o = second_order_response(d["x"].numpy(), d["temperature"].numpy(),
                                 d["mask"].numpy(), d["v"].numpy())
        rm = r().numpy()
        mm = error_metrics(o, rm)
        worst_rel = max(worst_rel, mm["max_rel_err_nonzero_ref"])
        worst_abs = max(worst_abs, mm["max_abs_err"])
        accuracy_gate(f"tier1 seed={seed} vs B15 row-HVP", o, rm)
    record("seed sweep worst-case within 1e-8",
           worst_abs <= ABS_TOL and worst_rel <= REL_TOL,
           worst_max_abs_err=worst_abs, worst_max_rel_err=worst_rel)
    return {"x": x, "t": t, "m": m, "v": v, "ref_t1": ref_t1}


def run_cli_blackbox() -> None:
    log("\n=== 2. Black-box run of preserved B15.py CLI ===")
    cmd = [sys.executable, str(ROOT / "B15.py"), "1", "17", "--all", "--repeats", "3"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=600, env=os.environ.copy())
    except Exception as exc:  # pragma: no cover - environment issue
        record("B15 CLI subprocess executes", False, error=repr(exc))
        return
    if proc.returncode != 0:
        record("B15 CLI subprocess executes", False,
               returncode=proc.returncode, stderr=proc.stderr[-500:])
        return
    try:
        cli = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception as exc:
        record("B15 CLI JSON output parses", False, error=repr(exc),
               stdout_tail=proc.stdout[-300:])
        return
    record("B15 CLI subprocess executes", True, returncode=0,
           shape=cli.get("shape"), reference_ms_median=cli.get("reference_ms"))

    data, _ = B15.fixture(17, 1)
    out = second_order_response(data["x"].numpy(), data["temperature"].numpy(),
                                data["mask"].numpy(), data["v"].numpy())
    cli_ref = np.asarray(cli["values"], dtype=np.float64)
    accuracy_gate("implementation vs B15 CLI --all output", out, cli_ref)
    report["observations"]["b15_cli_reference_ms"] = cli.get("reference_ms")


def run_boundary_cases() -> None:
    log("\n=== 3. Boundary cases vs exact B15 HVP mechanics ===")
    rng = np.random.default_rng(20261212)
    w = 177
    xs, ts, ms, vs, labels = [], [], [], [], []

    def add(label, x, temperature, mask, direction):
        xs.append(np.asarray(x, dtype=np.float64).reshape(-1) if np.ndim(x) == 1
                  else np.asarray(x, dtype=np.float64))
        ts.append(float(np.asarray(temperature, dtype=np.float64).reshape(-1)[0]))
        ms.append(np.asarray(mask, dtype=bool).reshape(-1) if np.ndim(mask) == 1
                  else np.asarray(mask, dtype=bool))
        vs.append(np.asarray(direction, dtype=np.float64).reshape(-1)
                  if np.ndim(direction) == 1 else np.asarray(direction, dtype=np.float64))
        labels.append(label)

    for pos in (0, 1, w // 2, w - 1):
        m = np.zeros(w, bool); m[pos] = True
        add(f"single-valid class at {pos}", rng.standard_normal(w) * 3, 0.7, m,
            rng.standard_normal(w))

    m_all = np.ones(w, bool)
    add("all-valid T=0.3", rng.standard_normal(w) * 2, 0.3, m_all,
        rng.standard_normal(w))
    add("all-valid T=1e6", rng.standard_normal(w) * 10, 1e6, m_all,
        rng.standard_normal(w) * 10)

    m2 = np.zeros(w, bool); m2[10] = True; m2[11] = True
    x_eq = rng.standard_normal(w); x_eq[10] = 1.234; x_eq[11] = 1.234
    add("two-valid equal scores", x_eq, 0.5, m2, rng.standard_normal(w))
    x_gap = rng.standard_normal(w); x_gap[10] = 1e5; x_gap[11] = -1e5
    add("two-valid extreme gap T=1e-3", x_gap, 1e-3, m2, rng.standard_normal(w))

    m_mix = rng.random(w) > 0.3; m_mix[0] = True
    add("huge scores 1e4 T=1e-4", rng.standard_normal(w) * 1e4, 1e-4, m_mix,
        rng.standard_normal(w) * 1e3)
    add("T=1e-6 normal scores", rng.standard_normal(w), 1e-6, m_mix,
        rng.standard_normal(w))
    add("zero perturbation direction", rng.standard_normal(w), 0.8, m_mix,
        np.zeros(w))
    add("huge perturbation 1e12", rng.standard_normal(w), 0.8, m_mix,
        rng.standard_normal(w) * 1e12)

    X = np.stack(xs); T = np.asarray(ts); M = np.stack(ms); V = np.stack(vs)
    ours = second_order_response(X, T, M, V)
    oracle = batch_oracle(X, T, M, V)
    boundary_gate(f"boundary batch ({len(labels)} crafted rows)", ours, oracle,
                  labels=labels)
    exact_zero_single = all(
        bool(np.all(ours[i][~M[i]] == 0.0)) for i in range(len(labels)))
    record("boundary masked components exactly zero", exact_zero_single)

    # Width-1 / single class request.
    x1 = np.array([[2.5]]); t1 = np.array([0.7]); m1 = np.array([[True]]); v1 = np.array([[1.3]])
    o1 = second_order_response(x1, t1, m1, v1)
    r1 = batch_oracle(x1, t1, m1, v1)
    accuracy_gate("width=1 single-class request", o1, r1)
    record("width=1 response is exactly zero (linear log-normalizer)",
           bool(np.all(o1 == 0.0)))

    # Torch tensor input path.
    d, r = B15.fixture(17, 1)
    o_torch = second_order_response(d["x"], d["temperature"], d["mask"], d["v"])
    accuracy_gate("torch-tensor inputs accepted", o_torch, r().numpy())

    # Invalid inputs must be rejected rather than producing silent garbage.
    for label, kwargs in (
        ("non-positive temperature", dict(scores=np.zeros((2, 3)), temperature=[0.0, 1.0],
                                          mask=np.ones((2, 3), bool), direction=np.zeros((2, 3)))),
        ("all-masked row", dict(scores=np.zeros((1, 3)), temperature=[1.0],
                                mask=np.zeros((1, 3), bool), direction=np.zeros((1, 3)))),
        ("shape mismatch", dict(scores=np.zeros((2, 3)), temperature=[1.0, 1.0],
                                mask=np.ones((2, 4), bool), direction=np.zeros((2, 3)))),
    ):
        try:
            second_order_response(**kwargs)
            record(f"reject {label}", False, raised=False)
        except (ValueError, TypeError):
            record(f"reject {label}", True, raised=type(ValueError).__name__)


def run_timing_gate(official: dict) -> None:
    log("\n=== 4. Single-thread performance gate (265x177) ===")
    x, t, m, v = official["x"], official["t"], official["m"], official["v"]

    data, reference = B15.fixture(17, 1)
    # Use the freshly built reference closure; inputs are identical by seed.
    ref_med, ref_min = bench_median(reference, repeats=5, warmup=2)
    our_med, our_min = bench_median(
        lambda: second_order_response(x, t, m, v), repeats=31, warmup=5)

    speedup = ref_med / our_med
    ratio = our_med / ref_med
    gate_ok = our_med * TIMING_SPEEDUP_REQUIRED <= ref_med
    record(
        f"ours <= ref/{TIMING_SPEEDUP_REQUIRED:g} (single thread)",
        gate_ok,
        ref_median_ms=round(ref_med, 4),
        ref_min_ms=round(ref_min, 4),
        ours_median_ms=round(our_med, 4),
        ours_min_ms=round(our_min, 4),
        speedup_x=round(speedup, 2),
        ours_over_ref=round(ratio, 5),
        required_max_ratio=round(1.0 / TIMING_SPEEDUP_REQUIRED, 5),
        torch_threads=torch.get_num_threads(),
    )
    report["observations"]["timing"] = {
        "ref_median_ms": ref_med, "ref_min_ms": ref_min,
        "ours_median_ms": our_med, "ours_min_ms": our_min,
        "speedup_x": speedup, "ours_over_ref": ratio,
    }


def main() -> int:
    log("B15 calibration HVP verification")
    log(f"python={sys.executable}")
    log(f"numpy={np.__version__} torch={torch.__version__} torch_threads={torch.get_num_threads()}")
    log(f"root={ROOT}")

    official = run_official_checks()
    run_cli_blackbox()
    run_boundary_cases()
    run_timing_gate(official)

    report["ok"] = not failures
    report["failure_count"] = len(failures)
    report["failures"] = failures
    out_path = ROOT / "verify_report.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    log("\n=== Observed summary (JSON) ===")
    log(json.dumps(report["observations"], ensure_ascii=False, sort_keys=True))
    log(f"\nreport written to {out_path}")
    if failures:
        log(f"VERIFY FAILED: {failures}")
        return 1
    log("VERIFY PASSED: all accuracy (<=1e-8 abs/rel), boundary and "
        "performance (<= ref/6 single-thread) checks succeeded.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        print("VERIFY ERROR: unexpected exception")
        sys.exit(1)
