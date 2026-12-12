# S25 — fast, exact-sign log-determinant difference for rank-one covariance updates

## Problem

The published reference material `S25.py` generates **410 small positive-definite
covariance groups** (tier `1`; tier `0` is a 20-group warm-up).  For each group
the double-precision inputs are:

- a diagonal baseline `D = diag(d₁ … d₅)`, where `dⱼ = low[i, j] · d[i]`;
- a rank-one perturbation `ε · v vᵀ`, with `v = u[i]` and
  `ε = 2^k`, `k ∈ {-50,…,-41}` (≈ 4.5e-16 … 4.5e-13).

The reported score per group is

```
Δ = log det(D + ε v vᵀ) − log det(D).
```

In the hardest cases `Δ` is as small as ≈ 2.8e-16 and the perturbation entries
are only a few ulps of the diagonal.  Directly forming the perturbed matrix in
float64 and subtracting two `slogdet` results loses the signal entirely: on the
published seed-17 batch the naive path exceeds the 1e-10 relative-error bound
for **all 410** groups, produces **8 wrong signs** and **8 exact zeros**
(observed by `verify.py`).

Requirements: relative error ≤ 1e-10, sign and order of magnitude preserved in
the near-mantissa regime, and the whole 410-group batch taking at most **1/20**
of the same-machine high-precision (`mpmath`, 66 dps) baseline published in
`S25.py`.

## Method

The matrix determinant lemma makes the answer a stable scalar expression:

```
det(D + ε v vᵀ) = det(D) · (1 + ε · vᵀ D⁻¹ v)
Δ = log1p( ε · Σⱼ vⱼ² / dⱼ )
```

No matrix is ever perturbed in float64, and `log1p` preserves `Δ` even when
`ε·Σ vⱼ²/dⱼ ~ 1e-16`.  The batch routine is fully vectorised NumPy; a scalar
`math.fsum` path is provided for single groups.

Observed on this machine (`/usr/local/bin/python3 verify.py`, see
`verify_report.json` for the latest numbers):

- worst relative error vs the 66-digit `S25.py` reference over seeds
  17 / 7 / 101 (410 groups each) and tier 0: **≈ 4e-16** (limit 1e-10);
- zero sign / order-of-magnitude mismatches, including the 350+ groups per seed
  with `|Δ| < 1e-12` (smallest observed `Δ ≈ 2.8e-16`);
- batch time of the vectorised implementation: **≈ 0.03–0.1 ms** versus the
  mpmath baseline **≈ 0.45–1.2 s** → **≈ 10⁴–10⁵× speed-up** (required: ≥ 20×).

## Files

| File | Role |
| --- | --- |
| `S25.py` | Published reference material (kept unchanged): fixture generator, 66-dps mpmath oracle and baseline timer. |
| `s25_solver.py` | Project implementation: `logdet_rankone_delta(...)` (vectorised batch), `logdet_rankone_delta_scalar(...)`, and an `S25.py`-compatible CLI (`python3 s25_solver.py 1 17 --all`). |
| `test_s25_solver.py` | Dependency-free test suite (8 tests) with an 80/500-digit mpmath oracle for hand-computed, zero, near-mantissa, signed, large-perturbation, random-batch and shape/validation cases. |
| `verify.py` | **Local verification entry point.** Runs the tests, runs `S25.py` as a subprocess for the published baseline, checks accuracy on multiple seeds/tiers, reports the naive-method failure diagnostic, and enforces the 20× timing gate. Prints `VERIFY_RESULT_JSON …` as its final line and exits non-zero on any failure. |
| `verify_report.json` | Structured observations from the latest `verify.py` run. |

## Run

```sh
/usr/local/bin/python3 verify.py            # full verification, exit 0 = pass
/usr/local/bin/python3 test_s25_solver.py   # unit/boundary tests only
/usr/local/bin/python3 s25_solver.py 1 17 --all   # fast solver JSON, same schema as S25.py
```

The verification takes roughly 10–15 seconds (most of it is the independent
mpmath reference runs).
