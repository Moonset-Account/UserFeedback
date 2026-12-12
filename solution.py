"""Sequential gated cumulative evidence checkpoints — exact and fast.

Task (S27)
----------
A stream of log-evidence increments arrives in groups of four.  Immediately
after the *third* item of each group is posted (zero-based indices
``2, 6, 10, ...``) the gate reports whether the cumulative evidence from
the very first item has reached the fixed threshold
``bound = 10 * 2**-16``.

The published fixture (see ``S27.py``) contains 12 000 binary64 increments:

* paired huge pulses ``+2**42`` at indices ``0 mod 4`` and ``-2**42`` at
  indices ``2 mod 4`` (the latter sitting exactly on a checkpoint);
* tiny increments ``k * 2**-16`` with integer ``k in [-5, 5]`` at the
  remaining positions.

Plain float64 accumulation gives wrong gate decisions: adding a
``~1e-4`` increment to a ``2**42`` pulse rounds the tiny term away (the
float64 ulp at ``2**42`` is ``2**-10``), and the later pulse cancellation
cannot reconstruct it.  The 70-digit ``Decimal`` reference in ``S27.py``
is exact but costs roughly 8 ms per run.

This module keeps the *exact* real cumulative sum for every decision:

1. Every fixture value is an exact integer multiple of ``2**-16``.  We
   convert the binary64 values to exact integer coefficients with power-of-
   two scaling (bit-exact, no rounding) and accumulate arbitrary-precision
   Python integers (NumPy object accumulation, or a rigorously guarded
   int64 group path for the canonical four-per-group checkpoints).
2. Inputs with finer binary scale fall back to a scalar pass that derives
   the common denominator exponent from ``float.as_integer_ratio`` and
   accumulates Python ints.

All gate results are therefore identical to the ``Decimal`` reference by
construction and by differential testing in ``verify.py``.

Public entry point
------------------
``gate_checkpoints(a, bound, checkpoints=None, *, group_size=4,
check_at=2) -> list[bool]``
"""

from __future__ import annotations

import itertools
import math
from typing import Optional, Sequence, Union

import numpy as np

#: The fixture's tiny increments and the threshold live on this binary grid.
SCALE_BITS = 16
SCALE_FACTOR = 1 << SCALE_BITS  # 2**16

#: Default group geometry from the task statement.
DEFAULT_GROUP_SIZE = 4
DEFAULT_CHECK_AT = 2  # third item of a four-item group (0-based)

_I64_MAX = np.iinfo(np.int64).max
_I64_MIN = np.iinfo(np.int64).min

ArrayLike = Union[Sequence[float], np.ndarray]


# ---------------------------------------------------------------------------
# Input handling
# ---------------------------------------------------------------------------

def _as_float64_1d(a: ArrayLike) -> np.ndarray:
    arr = np.asarray(a, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"expected a 1-D sequence of increments, got shape {arr.shape}")
    if arr.size and not np.all(np.isfinite(arr)):
        raise ValueError("increments must all be finite binary64 numbers")
    return arr


def _resolve_checkpoints(
    n: int,
    checkpoints: Optional[ArrayLike],
    group_size: int,
    check_at: int,
) -> np.ndarray:
    if group_size < 1:
        raise ValueError("group_size must be >= 1")
    if not (0 <= check_at < group_size):
        raise ValueError("check_at must be within [0, group_size - 1]")
    if checkpoints is None:
        cp = np.arange(check_at, n, group_size, dtype=np.int64)
    else:
        cp = np.asarray(checkpoints, dtype=np.int64).reshape(-1)
        if cp.size and (np.any(cp < 0) or np.any(cp >= n)):
            raise IndexError("checkpoint indices must lie within the increment sequence")
    return cp


# ---------------------------------------------------------------------------
# Exact coefficient extraction on the 2**-16 grid
# ---------------------------------------------------------------------------

def _scale16_int64_coefficients(arr: np.ndarray) -> Optional[np.ndarray]:
    """Return exact coefficients ``c`` with ``arr[i] == c[i] * 2**-16``.

    Returns an int64 array when every coefficient is an exact integer that
    fits int64; ``None`` if the array is not exactly on the ``2**-16`` grid
    (or contains non-finite values / out-of-range coefficients).

    ``np.ldexp(x, 16)`` is exact for a finite binary64 ``x`` (it only moves
    the binary exponent), so the integrality test is exact.
    """
    prod = np.ldexp(arr, SCALE_BITS)  # arr * 2**16, exact scaling
    if not np.all(np.isfinite(prod)):
        return None
    rounded = np.rint(prod)
    if not np.all(prod == rounded):
        return None  # some value has a finer denominator than 2**-16
    if int(np.max(np.abs(rounded), initial=0.0)) > _I64_MAX:
        return None  # coefficients too large for int64
    return rounded.astype(np.int64)


def _scale16_bound_coefficient(bound: float) -> Optional[int]:
    """Exact threshold coefficient on the ``2**-16`` grid, or ``None``."""
    bp = math.ldexp(float(bound), SCALE_BITS)  # bound * 2**16, exact scaling
    if not math.isfinite(bp) or not bp.is_integer():
        return None
    coef = int(bp)  # exact integer value of the integral float
    if coef > _I64_MAX or coef < _I64_MIN:
        return None
    return coef


# ---------------------------------------------------------------------------
# Exact accumulation paths
# ---------------------------------------------------------------------------

def _gates_full_object_prefix(
    coef64: np.ndarray,
    bound_coef: int,
    cp: np.ndarray,
) -> list[bool]:
    """Exact gates via Python-int prefix sums over the whole sequence."""
    # int64 -> object array of genuine Python ints (C-level conversion).
    coef_obj = coef64.astype(object)
    prefix = np.cumsum(coef_obj)  # object accumulation never overflows
    values = prefix[cp]
    return [bool(int(v) >= bound_coef) for v in values.tolist()]


def _gates_canonical_groups(
    coef64: np.ndarray,
    bound_coef: int,
    cp: np.ndarray,
    group_size: int,
    check_at: int,
) -> Optional[list[bool]]:
    """Fast exact path for one checkpoint after ``check_at`` in every group.

    For checkpoint k at index ``k*group_size + check_at`` the exact prefix
    is::

        V_k = sum(all items of complete groups j < k)
              + sum(items [k*g .. k*g+check_at])   # through the checkpoint

    Per-group int64 reductions are proven overflow-free because every
    coefficient is bounded by ``C`` and we require ``group_size * C <=
    int64 max``.  The per-group totals are then materialised as exact
    Python ints (``ndarray.tolist``) and the cumulative carry is built with
    ``itertools.accumulate`` / list comprehension, i.e. arbitrary
    precision throughout.
    """
    n = coef64.shape[0]
    k_count = cp.shape[0]
    if k_count == 0:
        return []
    # Must be exactly the canonical arithmetic progression.
    expected = np.arange(check_at, n, group_size, dtype=np.int64)
    if expected.shape != cp.shape or not np.array_equal(expected, cp):
        return None

    c_max = int(np.max(np.abs(coef64), initial=0))
    if group_size * c_max > _I64_MAX:
        return None  # per-group int64 reductions could overflow

    head_len = check_at + 1
    # Heads: the ``check_at + 1`` items ending at each checkpoint.  Fancy
    # indexing (instead of a full-group reshape) also handles a short final
    # group whose items after the last checkpoint may be missing.
    head_indices = (
        np.arange(k_count, dtype=np.int64)[:, None] * group_size
        + np.arange(head_len, dtype=np.int64)[None, :]
    )
    heads = coef64[head_indices].sum(axis=1)
    heads_py = heads.tolist()  # exact Python ints

    if k_count == 1:
        return [bool(h >= bound_coef) for h in heads_py]

    # Totals of the K-1 fully-completed groups preceding checkpoint K-1.
    prior_full = coef64[: (k_count - 1) * group_size].reshape(k_count - 1, group_size).sum(axis=1)
    # carry[k] = sum of full groups j < k: [0, full_0, full_0+full_1, ...].
    carries = [0] + list(itertools.accumulate(prior_full.tolist()))
    return [bool(carry + head >= bound_coef)
            for carry, head in zip(carries, heads_py)]


def gate_checkpoints_scalar(
    a: ArrayLike,
    bound: float,
    checkpoints: Optional[ArrayLike] = None,
    *,
    group_size: int = DEFAULT_GROUP_SIZE,
    check_at: int = DEFAULT_CHECK_AT,
) -> list[bool]:
    """Reference-grade sequential exact gate using arbitrary Python ints.

    Every binary64 input is an exact rational with a power-of-two
    denominator.  We choose the largest reduced denominator exponent ``E``
    across all increments and the threshold and rescale every value to the
    integer grid ``2**-E``.  The sequence is then accumulated exactly in
    order and each checkpoint is compared with the threshold coefficient.

    This is the independent fallback / oracle used by ``verify.py``.
    """
    arr = _as_float64_1d(a)
    cp = _resolve_checkpoints(arr.shape[0], checkpoints, group_size, check_at)
    if cp.size == 0:
        return []

    floats = [float(x) for x in arr]
    bound_f = float(bound)

    scale_exp = 0
    for x in floats + [bound_f]:
        _, den = x.as_integer_ratio()
        d = den.bit_length() - 1  # denominator == 2**d
        if d > scale_exp:
            scale_exp = d

    b_num, b_den = bound_f.as_integer_ratio()
    b_exp = b_den.bit_length() - 1
    bound_coef = b_num << (scale_exp - b_exp)

    cp_list = [int(p) for p in cp.tolist()]
    wanted = set(cp_list)
    answers: dict[int, bool] = {}

    acc = 0
    for i, x in enumerate(floats):
        num, den = x.as_integer_ratio()
        d = den.bit_length() - 1
        acc += num << (scale_exp - d)
        if i in wanted:
            answers[i] = acc >= bound_coef
    if len(answers) != len(wanted):
        raise RuntimeError("internal error: not all checkpoints were reached")
    return [answers[p] for p in cp_list]


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def gate_checkpoints(
    a: ArrayLike,
    bound: float = 10.0 * math.ldexp(1.0, -SCALE_BITS),
    checkpoints: Optional[ArrayLike] = None,
    *,
    group_size: int = DEFAULT_GROUP_SIZE,
    check_at: int = DEFAULT_CHECK_AT,
) -> list[bool]:
    """Return the gate result at every checkpoint, exactly.

    Parameters
    ----------
    a:
        One-dimensional sequence of log-evidence increments (binary64
        values; numpy arrays, lists and tuples accepted).
    bound:
        Threshold cumulative evidence.  Defaults to the task threshold
        ``10 * 2**-16``.
    checkpoints:
        Optional explicit checkpoint indices.  Defaults to
        ``np.arange(check_at, len(a), group_size)`` — indices
        ``2, 6, 10, ...`` for the default four-item groups.
    group_size, check_at:
        Group geometry used for the default checkpoints and the fast path.

    Returns
    -------
    list[bool]
        One boolean per checkpoint, in checkpoint order.  The result is
        exact: it agrees with a 70-digit ``Decimal`` accumulation of the
        same binary64 inputs.
    """
    arr = _as_float64_1d(a)
    n = arr.shape[0]
    cp = _resolve_checkpoints(n, checkpoints, group_size, check_at)
    if cp.size == 0:
        return []

    # Fast exact route for values on the published 2**-16 grid.
    coef64 = _scale16_int64_coefficients(arr)
    bound_coef = _scale16_bound_coefficient(bound)
    if coef64 is not None and bound_coef is not None:
        canonical_cp = np.arange(check_at, n, group_size, dtype=np.int64)
        is_canonical = (
            checkpoints is None
            or (cp.shape == canonical_cp.shape and np.array_equal(cp, canonical_cp))
        )
        if is_canonical:
            fast = _gates_canonical_groups(
                coef64, bound_coef, cp, group_size, check_at
            )
            if fast is not None:
                return fast
        # General checkpoint layout on the same exact grid.
        return _gates_full_object_prefix(coef64, bound_coef, cp)

    # Finer binary scale or out-of-int64 magnitudes: arbitrary precision.
    return gate_checkpoints_scalar(
        arr, bound, cp, group_size=group_size, check_at=check_at
    )


# ---------------------------------------------------------------------------
# Command-line companion: same fixture/output contract as S27.py
# ---------------------------------------------------------------------------

def _main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    import json
    from time import perf_counter_ns

    p = argparse.ArgumentParser(description="Fast exact S27 sequential gate")
    p.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    p.add_argument("seed", type=int, nargs="?", default=17)
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--all", action="store_true")
    p.add_argument("--compare", action="store_true",
                   help="also time the published Decimal reference (S27.ref)")
    args = p.parse_args(argv)

    import S27  # published reference material, kept next to this module

    rng = np.random.default_rng(args.seed)
    fixture, reference = S27.fixture(rng, args.tier)
    a, bound, probes = fixture["a"], fixture["bound"], fixture["probes"]

    def run_ours() -> list[bool]:
        return gate_checkpoints(a, bound, probes)

    result = np.asarray(run_ours())
    readings = []
    for _ in range(max(1, args.repeats)):
        start = perf_counter_ns()
        run_ours()
        readings.append((perf_counter_ns() - start) / 1e6)
    values = result.tolist() if args.all else result.ravel()[:12].tolist()
    report = dict(
        shape=list(result.shape),
        values=values,
        reference_ms=float(np.median(readings)),  # schema-compatible key: our median
        implementation="solution.gate_checkpoints",
    )
    if args.compare:
        ref_readings = []
        for _ in range(max(1, args.repeats)):
            start = perf_counter_ns()
            reference()
            ref_readings.append((perf_counter_ns() - start) / 1e6)
        ref_median = float(np.median(ref_readings))
        ours_median = float(np.median(readings))
        report["s27_decimal_ref_ms"] = ref_median
        report["speedup"] = ref_median / ours_median if ours_median > 0 else float("inf")
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
