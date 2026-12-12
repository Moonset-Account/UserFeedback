"""Batched minimum-norm least-squares fit for per-sample valid rows.

For every sample i we solve

    x_i = argmin_x ||A_i[valid_i] x - y_i[valid_i]||_2

returning the minimum-Euclidean-norm solution when the valid-row design matrix
is rank deficient.  That is exactly the Moore-Penrose solution of the masked
system, so a single batched SVD over all samples replaces the per-sample
``torch.linalg.pinv`` loop while keeping the same truncation semantics
(relative cutoff ``rtol * s_max``, strict ``>`` comparison).
"""

from __future__ import annotations

import argparse
import json
import warnings
from statistics import median
from time import perf_counter_ns

import numpy as np
import torch

# Single-threaded execution is part of the measurement contract.
torch.set_num_threads(1)

RTOL = 1e-9


def gen(seed):
    return torch.Generator().manual_seed(seed)


def fixture(seed, tier):
    """Identical fixture generator to the public reference B09.py."""
    g = gen(seed)
    n, w, k = (7, 8, 3) if not tier else (325, 32, 5)
    A = torch.randint(-12, 13, (n, w, k), generator=g).double()
    A[::5, :, -1] = A[::5, :, 0]
    if tier:
        A[1::5, :, -1] = (
            A[1::5, :, 0]
            + A[1::5, :, 1] * 0.0001
            + torch.randn(A[1::5, :, 0].shape, generator=g, dtype=torch.double) * 4e-05
        )
    Y = torch.randn((n, w), generator=g, dtype=torch.double)
    valid = torch.rand((n, w), generator=g) > 0.23
    valid[1::9, 1:] = False
    return {"n": n, "w": w, "k": k, "A": A, "Y": Y, "valid": valid}


def solve(A, Y, valid, rtol: float = RTOL):
    """Return the (n, k) minimum-norm least-squares coefficients.

    ``A``: (n, w, k) design matrices, ``Y``: (n, w) targets,
    ``valid``: (n, w) boolean row-use mask.  Invalid rows are dropped by
    zero-weighting, which leaves the nonzero spectrum of each sample's design
    matrix untouched (the mask is a row selection).
    """
    if A.ndim != 3 or Y.shape != A.shape[:2] or valid.shape != Y.shape:
        raise ValueError("expected A:(n,w,k), Y:(n,w), valid:(n,w)")

    work = torch.promote_types(A.dtype, torch.float64)
    A = A.to(work)
    Y = Y.to(work)
    valid = valid.to(torch.bool)

    Am = A * valid.unsqueeze(-1)          # drop invalid rows
    Ym = Y * valid

    U, S, Vh = torch.linalg.svd(Am, full_matrices=False)

    # Reference truncation: keep s > rtol * s_max (strict), s_max = S[:, 0].
    cutoff = S[:, :1] * rtol
    keep = S > cutoff
    safe = torch.where(keep, S, torch.ones_like(S))
    Sinv = torch.where(keep, safe.reciprocal(), torch.zeros_like(S))

    # x = V diag(1/s) U^T y, computed with two batched products.
    proj = torch.bmm(U.transpose(-1, -2), Ym.unsqueeze(-1)).squeeze(-1)
    return torch.bmm(Vh.transpose(-1, -2), (proj * Sinv).unsqueeze(-1)).squeeze(-1)


def solve_fixture(seed, tier):
    return solve(**{k: v for k, v in fixture(seed, tier).items() if k in ("A", "Y", "valid")})


def _summarize(result, repeat=1, print_all=False):
    """Emit the same JSON schema as the public reference B09.py so the two
    can be compared value-for-value.  ``reference_ms`` is the median wall time
    of one call to this implementation's solver."""
    readings = []
    for _ in range(repeat):
        start = perf_counter_ns()
        values = result()
        readings.append((perf_counter_ns() - start) / 1e6)
    array = np.asarray(values)
    shown = array.tolist() if print_all else array.ravel()[:12].tolist()
    print(
        json.dumps(
            {
                "shape": list(array.shape),
                "values": shown,
                "reference_ms": median(readings),
            },
            ensure_ascii=False,
            allow_nan=False,
        )
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    parser.add_argument("seed", type=int, nargs="?", default=17)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)

    data = fixture(args.seed, args.tier)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        _summarize(lambda: solve(data["A"], data["Y"], data["valid"]), args.repeats, args.all)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
