"""Local verification entry point for the B09 least-squares task.

Run with::

    /usr/local/bin/python3 verify.py

Checks, against the untouched public reference ``B09.py``:

* coefficients match on every sample (absolute AND relative tolerance 1e-8),
* the reported coefficients are least-squares optimal on the valid rows,
* they are the minimum-Euclidean-norm solution when non-unique,
* degenerate / near-collinear / ordinary rows mixed in one batch behave,
* the batched solve is at most one quarter of the per-sample reference time.

Any failure exits non-zero; all observed values are printed either way.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
import warnings
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import numpy as np
import torch

warnings.filterwarnings("ignore")
torch.set_num_threads(1)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ABS_TOL = 1e-8
REL_TOL = 1e-8
SPEEDUP_REQUIRED = 4.0  # solution must take at most 1/4 of the reference time

import solution  # noqa: E402


def load_reference():
    path = HERE / "B09.py"
    spec = importlib.util.spec_from_file_location("b09_public_reference", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reference_solve(data):
    A, Y, valid = data["A"], data["Y"], data["valid"]
    return torch.stack(
        [torch.linalg.pinv(a[m], rtol=1e-09) @ y[m] for a, y, m in zip(A, Y, valid)]
    )


def failures_from_diff(name, got, want, report):
    diff = (got - want).abs()
    tol = ABS_TOL + REL_TOL * want.abs()
    bad = int((diff > tol).sum())
    worst = int(torch.argmax(diff / tol).item())
    report.append(
        {
            "check": f"{name}: tolerance",
            "n_values": int(got.numel()),
            "n_violations": bad,
            "max_abs_diff": float(diff.max().item()) if got.numel() else 0.0,
            "max_tol_ratio": float((diff / tol).max().item()) if got.numel() else 0.0,
            "worst_index": [int(i) for i in np.unravel_index(worst, tuple(got.shape))]
            if got.numel()
            else [],
            "ok": bad == 0,
        }
    )
    return bad == 0


def check_residual_optimality(name, data, x, report):
    """SSE of x must not exceed SSE of reference; x must lie in rowspace of the
    valid design matrix (minimum norm) for rank-deficient samples."""
    A, Y, valid = data["A"], data["Y"], data["valid"]
    Am = A * valid.unsqueeze(-1)
    Ym = Y * valid
    pred = torch.bmm(Am, x.unsqueeze(-1)).squeeze(-1)
    sse = ((pred - Ym) ** 2).sum(dim=1)
    ref = reference_solve(data)
    ref_sse = ((torch.bmm(Am, ref.unsqueeze(-1)).squeeze(-1) - Ym) ** 2).sum(dim=1)
    # Allow only reference-level rounding in the objective.
    sse_slack = ABS_TOL + REL_TOL * ref_sse.clamp_min(1.0)
    sse_bad = int((sse > ref_sse + sse_slack).sum())

    # Minimum-norm: the component of x orthogonal to row(A_valid) must vanish.
    _, _, Vh = torch.linalg.svd(Am, full_matrices=False)
    rank = (torch.linalg.svdvals(Am) > (torch.linalg.svdvals(Am)[:, :1] * 1e-9)).sum(dim=1)
    # Project onto the numerical row space and measure the leftover.
    coef = torch.bmm(Vh, x.unsqueeze(-1)).squeeze(-1)
    mask = torch.zeros_like(coef, dtype=torch.bool)
    for i in range(coef.shape[0]):
        mask[i, : int(rank[i])] = True
    off_rowspace = torch.where(mask, torch.zeros_like(coef), coef).abs()
    scale = x.abs().max(dim=1).values.clamp_min(1.0)
    norm_bad = int((off_rowspace.max(dim=1).values > ABS_TOL + REL_TOL * scale).sum())

    report.append(
        {
            "check": f"{name}: least-squares optimality",
            "max_sse_excess": float((sse - ref_sse).max().item()),
            "rank_deficient_samples": int((rank < Am.shape[-1]).sum()),
            "violations": sse_bad,
            "ok": sse_bad == 0,
        }
    )
    report.append(
        {
            "check": f"{name}: minimum-norm on row space",
            "violations": norm_bad,
            "ok": norm_bad == 0,
        }
    )
    return sse_bad == 0 and norm_bad == 0


def synth_cases():
    """Hand-built batches mixing ordinary, near-collinear and exactly
    degenerate samples, including samples with fewer valid rows than unknowns
    and samples with no valid rows at all."""
    g = torch.Generator().manual_seed(20261212)
    cases = []

    # 1. exact duplicate column (rank 1 less), ordinary rows beside it.
    n, w, k = 6, 9, 4
    A = torch.randint(-9, 10, (n, w, k), generator=g).double()
    A[0, :, 3] = A[0, :, 1]                 # exactly degenerate
    A[1, :, 3] = A[1, :, 1] + 1e-13         # numerically duplicate
    A[2] = 0.0                              # zero design matrix
    A[3, :, 2] = A[3, :, 0] * 3.0 + A[3, :, 1]  # exact linear combination
    Y = torch.randn((n, w), generator=g, dtype=torch.double)
    valid = torch.ones((n, w), dtype=torch.bool)
    valid[4, :] = False                     # no valid rows at all
    valid[5, 2:] = False                    # only 2 valid rows < k
    cases.append(("mixed-degeneracy", {"A": A, "Y": Y, "valid": valid}))

    # 2. Near-collinear designs at realistic magnitudes, plus samples whose
    #    spectrum straddles the rtol*max truncation boundary.  Built from an
    #    explicit SVD so the singular values are controlled exactly while the
    #    coefficients themselves stay O(1) (no amplifying direction).
    n, w, k = 6, 16, 5
    targets = [
        [1.0, 1e-1, 1e-2, 1e-3, 1e-4],      # ordinary, well conditioned
        [1.0, 1e-2, 1e-4, 1e-6, 1e-7],      # near-collinear tail, above cutoff
        [1.0, 1e-2, 1e-4, 1e-6, 1e-11],     # tail below cutoff -> rank 4
        [1.0, 1e-2, 1e-4, 2e-9, 5e-10],     # just above / below rtol = 1e-9
        [1.0, 3e-9, 1e-9, 1e-10, 1e-12],    # several singular values at cut
        [1.0, 1e-2, 1e-4, 1e-6, 0.0],       # exactly zero singular value
    ]
    A = torch.empty((n, w, k), dtype=torch.float64)
    for i, svals in enumerate(targets):
        U, _ = torch.linalg.qr(torch.randn((w, k), generator=g, dtype=torch.float64))
        V, _ = torch.linalg.qr(torch.randn((k, k), generator=g, dtype=torch.float64))
        A[i] = U @ torch.diag(torch.tensor(svals, dtype=torch.float64)) @ V.T
    Y = torch.randn((n, w), generator=g, dtype=torch.double)
    valid = torch.ones((n, w), dtype=torch.bool)
    valid[1, 3:] = False                    # partial row selection on a degenerate sample
    cases.append(("near-collinear", {"A": A, "Y": Y, "valid": valid}))

    return cases


def timeit(fn, repeat=25):
    fn()  # warm-up
    times = []
    for _ in range(repeat):
        start = time.perf_counter()
        fn()
        times.append(time.perf_counter() - start)
    return min(times), float(np.median(times))


def run_cli(script, tier, seed, extra=()):
    """Run a script's CLI exactly as a user would and return its parsed JSON."""
    import subprocess

    out = subprocess.run(
        [sys.executable, str(HERE / script), str(tier), str(seed), *extra],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(HERE),
    )
    return json.loads(out.stdout)


def check_cli_parity(report):
    """End-to-end: our CLI output must match the reference CLI output."""
    ok = True
    for tier, seed, extra in ((0, 17, ("--all",)), (1, 17, ("--all",)), (1, 3, ()), (2, 987654321, ())):
        ref = run_cli("B09.py", tier, seed, extra)
        ours = run_cli("solution.py", tier, seed, extra)
        same_shape = ref["shape"] == ours["shape"]
        a = np.asarray(ours["values"], dtype=float)
        b = np.asarray(ref["values"], dtype=float)
        tol = ABS_TOL + REL_TOL * np.abs(b)
        bad = int((np.abs(a - b) > tol).sum())
        passed = same_shape and bad == 0
        report.append(
            {
                "check": f"CLI parity tier{tier}/seed{seed}{' -all' if extra else ''}",
                "shape_match": same_shape,
                "n_values": int(a.size),
                "violations": bad,
                "max_abs_diff": float(np.abs(a - b).max()) if a.size else 0.0,
                "reference_ms": ref["reference_ms"],
                "solution_ms": ours["reference_ms"],
                "ok": passed,
            }
        )
        ok &= passed
    return ok


def main():
    reference_mod = load_reference()
    report = []
    ok = True

    # --- functional equivalence on the published fixture, both tiers/seeds ---
    for tier in (0, 1, 2):
        for seed in (17, 3, 987654321):
            data = reference_mod.fixture(seed, tier)[0]
            got = solution.solve(data["A"], data["Y"], data["valid"])
            want = reference_solve(data)
            if got.shape != want.shape:
                report.append(
                    {
                        "check": f"tier{tier}/seed{seed}: shape",
                        "got": list(got.shape),
                        "want": list(want.shape),
                        "ok": False,
                    }
                )
                ok = False
                continue
            ok &= failures_from_diff(f"tier{tier}/seed{seed}", got, want, report)
            ok &= check_residual_optimality(f"tier{tier}/seed{seed}", data, got, report)

    # --- hand-built degenerate / boundary batches ---
    for name, data in synth_cases():
        got = solution.solve(data["A"], data["Y"], data["valid"])
        want = reference_solve(data)
        shape_ok = got.shape == want.shape
        report.append(
            {"check": f"{name}: shape", "got": list(got.shape), "want": list(want.shape), "ok": shape_ok}
        )
        if shape_ok:
            ok &= failures_from_diff(name, got, want, report)
            ok &= check_residual_optimality(name, data, got, report)
        else:
            ok = False

    # --- performance on the 325-sample tier, single thread ---
    data = reference_mod.fixture(17, 1)[0]
    ref_best, ref_med = timeit(lambda: reference_solve(data))
    our_best, our_med = timeit(lambda: solution.solve(data["A"], data["Y"], data["valid"]))
    ratio = ref_med / our_med if our_med else float("inf")
    report.append(
        {
            "check": "performance (325 x 32 x 5, single thread)",
            "reference_median_ms": ref_med * 1e3,
            "reference_best_ms": ref_best * 1e3,
            "solution_median_ms": our_med * 1e3,
            "solution_best_ms": our_best * 1e3,
            "speedup_median": ratio,
            "required_speedup": SPEEDUP_REQUIRED,
            "ok": ratio >= SPEEDUP_REQUIRED,
        }
    )
    ok &= ratio >= SPEEDUP_REQUIRED

    # --- end-to-end CLI parity with the public reference ---
    ok &= check_cli_parity(report)

    print(
        json.dumps(
            {
                "tolerance": {"absolute": ABS_TOL, "relative": REL_TOL},
                "checks": report,
            },
            ensure_ascii=False,
            indent=2,
        )
    )

    total = len(report)
    bad = sum(1 for item in report if not item["ok"])
    print(f"\nresult: {total - bad}/{total} checks passed; {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
