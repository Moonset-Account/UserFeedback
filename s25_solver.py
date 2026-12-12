"""S25: fast and stable log-determinant difference for rank-one updates.

Problem
-------
For each of 410 small positive-definite covariance groups the data are given in
double precision as a diagonal baseline ``D = diag(d_1, ..., d_k)`` and a
rank-one perturbation ``eps * v v^T``.  The required score is

    delta = log det(D + eps * v v^T) - log det(D).

In the hardest tier ``eps`` is a power of two in ``[2**-50, 2**-41]`` and the
entries of ``eps * v v^T`` are only a few ulps of the diagonal, so forming
``D + eps * v v^T`` in float64 and subtracting two ``slogdet`` values destroys
the result (wrong sign, zero or arbitrary magnitude).

Method
------
The matrix determinant lemma gives the exact identity

    det(D + eps * v v^T) = det(D) * (1 + eps * v^T D^{-1} v),

hence

    delta = log1p(eps * sum_j (v_j**2 / d_j)).

This evaluates the tiny perturbation through a single scalar coupling and uses
``log1p``, so values around 1e-16 keep their sign and order of magnitude with
float64 relative error at the round-off level (~1e-15), far inside the required
1e-10.  The batch routine is fully vectorised; a correctly-rounded scalar path
using ``math.fsum`` is provided for single groups.

The command line mirrors the published ``S25.py`` interface and emits the same
JSON schema (plus ``solve_ms``), so it can be used as a drop-in fast entry
point::

    /usr/local/bin/python3 s25_solver.py 1 17 --all
"""

from __future__ import annotations

import argparse
import json
import math
from statistics import median
from time import perf_counter_ns

import numpy as np

ACCURACY_TOLERANCE = 1e-10
SPEEDUP_REQUIRED = 20.0


def logdet_rankone_delta(diagonal, epsilon, u):
    """Return ``logdet(D + eps u u^T) - logdet(D)`` via the determinant lemma.

    Parameters
    ----------
    diagonal : array_like, shape (..., k)
        Positive diagonal entries ``d_j`` of the baseline ``D``.
    epsilon : array_like, shape (...) or scalar
        Rank-one scale (positive for the published fixture; signed values are
        supported as long as the updated matrix stays positive definite).
    u : array_like, shape (..., k)
        Rank-one vector ``v``.

    Returns
    -------
    numpy.ndarray or float
        The log-determinant difference for every leading batch index.
    """
    diag = np.asarray(diagonal, dtype=np.float64)
    vec = np.asarray(u, dtype=np.float64)
    eps = np.asarray(epsilon, dtype=np.float64)

    if diag.ndim == 0 or vec.ndim == 0:
        raise ValueError("diagonal and u must have at least one dimension (k >= 1)")
    if diag.shape != vec.shape:
        raise ValueError(
            f"diagonal shape {diag.shape} and u shape {vec.shape} must match exactly"
        )
    if not np.all(np.isfinite(diag)) or not np.all(np.isfinite(vec)) or not np.all(
        np.isfinite(eps)
    ):
        raise ValueError("all inputs must be finite")
    if np.any(diag <= 0.0):
        raise ValueError("diagonal baseline entries must be strictly positive")

    # Coupling s = u^T D^{-1} u.  Pairwise summation in float64 is ample for
    # k = 5 (the published batch size); the scalar path uses math.fsum.
    coupling = np.sum(vec * vec / diag, axis=-1)
    x = eps * coupling
    return np.log1p(x)


def logdet_rankone_delta_scalar(diagonal, epsilon, u):
    """Scalar, accurately-summed version for one group of length ``k``."""
    diag = [float(d) for d in diagonal]
    vec = [float(v) for v in u]
    eps = float(epsilon)
    if len(diag) != len(vec) or not diag:
        raise ValueError("diagonal and u must be non-empty equal-length sequences")
    if any(d <= 0.0 for d in diag):
        raise ValueError("diagonal baseline entries must be strictly positive")
    coupling = math.fsum((v * v) / d for v, d in zip(vec, diag))
    return math.log1p(eps * coupling)


# Backwards/ergonomic aliases.
solve_batch = logdet_rankone_delta
solve_group = logdet_rankone_delta_scalar


def _run_cli(tier: int, seed: int, repeats: int, print_all: bool) -> dict:
    # Imported lazily so the module stays usable without the reference script
    # being on the path; when run as a script its own directory is on sys.path.
    import S25

    rng = np.random.default_rng(seed)
    data, _reference = S25.fixture(rng, tier)
    # S25 builds the diagonal baseline inline as low * d[:, None].
    diagonal = np.asarray(data["low"], dtype=np.float64) * np.asarray(
        data["d"], dtype=np.float64
    )[:, None]
    epsilon = np.asarray(data["epsilon"], dtype=np.float64)
    u = np.asarray(data["u"], dtype=np.float64)

    readings = []
    result = None
    for _ in range(max(1, repeats)):
        start = perf_counter_ns()
        result = logdet_rankone_delta(diagonal, epsilon, u)
        readings.append((perf_counter_ns() - start) / 1e6)

    result = np.asarray(result, dtype=np.float64)
    values = result.tolist() if print_all else result.ravel()[:12].tolist()
    return {
        "shape": list(result.shape),
        "values": values,
        "solve_ms": median(readings),
        "repeats_ms": readings,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Fast S25 log-determinant rank-one-update solver."
    )
    parser.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    parser.add_argument("seed", type=int, nargs="?", default=17)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)

    payload = _run_cli(args.tier, args.seed, args.repeats, args.all)
    print(
        json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
