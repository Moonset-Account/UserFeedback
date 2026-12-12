"""Tests for ``s25_solver``.

Runs with the standard interpreter (no pytest required)::

    /usr/local/bin/python3 test_s25_solver.py

Every numerical oracle uses mpmath at 80 decimal digits and treats the
double-precision inputs as their exact binary values, matching the published
``S25.py`` reference methodology.
"""

from __future__ import annotations

import math
import traceback

import numpy as np

from s25_solver import (
    ACCURACY_TOLERANCE,
    logdet_rankone_delta,
    logdet_rankone_delta_scalar,
)


def _mp_oracle(diagonal, epsilon, u, dps: int = 80) -> float:
    """High-precision log-determinant difference for one group (full det)."""
    import mpmath as mp

    with mp.workdps(dps):
        diag = [float(d) for d in diagonal]
        vec = [float(v) for v in u]
        eps = float(epsilon)
        D = mp.diag([mp.mpf(d) for d in diag])
        V = mp.matrix([mp.mpf(v) for v in vec])  # k x 1 column (as in S25)
        M = D + mp.mpf(eps) * (V * V.T)
        return float(mp.log(mp.det(M)) - mp.log(mp.det(D)))


def _assert_close(got: float, expected: float, label: str, tol: float = ACCURACY_TOLERANCE):
    if expected == 0.0:
        if got != 0.0:
            raise AssertionError(f"{label}: expected exact 0, got {got!r}")
        return
    rel = abs(got - expected) / abs(expected)
    if rel > tol:
        raise AssertionError(
            f"{label}: rel error {rel:.3e} > {tol:.0e} "
            f"(got {got!r}, expected {expected!r})"
        )
    if math.copysign(1.0, got) != math.copysign(1.0, expected):
        raise AssertionError(f"{label}: sign mismatch (got {got!r}, expected {expected!r})")
    # Order of magnitude must be preserved (within one decade is too loose;
    # the tolerance above already guarantees it for normal values).
    if abs(got) > 0.0 and abs(expected) > 0.0:
        if abs(math.log10(abs(got)) - math.log10(abs(expected))) > 0.5:
            raise AssertionError(f"{label}: order of magnitude lost")


def test_hand_computed_case():
    # D = diag(1, 2), v = (1, 1), eps = 1 -> log(1 + 1*(1 + 1/2)) = log(2.5)
    got = logdet_rankone_delta(np.array([1.0, 2.0]), 1.0, np.array([1.0, 1.0]))
    expected = math.log(2.5)
    assert abs(float(got) - expected) <= 1e-15
    assert abs(logdet_rankone_delta_scalar([1.0, 2.0], 1.0, [1.0, 1.0]) - expected) <= 1e-15


def test_zero_perturbation_is_exactly_zero():
    diag = np.array([[1.0, 2.0, 3.0], [0.5, 4.0, 9.0]])
    u = np.array([[1.0, 2.0, 3.0], [2.0, -1.0, 0.5]])
    got = logdet_rankone_delta(diag, 0.0, u)
    assert np.all(got == 0.0), got
    assert logdet_rankone_delta_scalar([1.0, 2.0], 0.0, [1.0, 1.0]) == 0.0


def test_tiny_perturbations_keep_sign_and_order():
    rng = np.random.default_rng(2024)
    cases = [
        ([1.0, 1.0, 1.0, 1.0, 1.0], 2.0**-53, [1.0, -2.0, 0.5, 1.5, -0.25]),
        ([0.4, 1.7, 3.3, 0.126, 12.6], 2.0**-50, [1.9, -1.1, 0.3, 2.0, -1.7]),
        ([2.0, 0.5, 4.0], 2.0**-60, [1.0, 1.0, 1.0]),
        ([1.0, 2.0, 3.0, 4.0, 5.0], 2.0**-80, [1.0, 1.0, 1.0, 1.0, 1.0]),
        ([1.0, 1.0, 1.0], 1e-300, [1.0, 2.0, 3.0]),
        ([0.126, 3.16, 12.6, 0.4], 8.881784197001252e-16, [-2.0, 2.0, -2.0, 2.0]),
    ]
    for i, (diag, eps, v) in enumerate(cases):
        # Extremely small eps needs more decimal digits so that 1 + eps*s is
        # not rounded back to 1 inside the high-precision determinant.
        dps = 500 if abs(eps) < 1e-100 else 80
        expected = _mp_oracle(diag, eps, v, dps=dps)
        got_vec = float(logdet_rankone_delta(np.asarray(diag), eps, np.asarray(v)))
        got_scalar = logdet_rankone_delta_scalar(diag, eps, v)
        _assert_close(got_vec, expected, f"tiny-case-{i}-vector")
        _assert_close(got_scalar, expected, f"tiny-case-{i}-scalar")
        assert got_vec > 0.0  # eps > 0 and PSD update -> strictly positive


def test_negative_perturbation_sign():
    # Negative eps is allowed while D + eps vv^T stays positive definite.
    diag = [1.0, 2.0, 3.0, 4.0, 5.0]
    v = [1.0, 1.0, 1.0, 1.0, 1.0]
    s = sum(1.0 / d for d in diag)  # 2.2833...
    eps = -1e-12
    assert 1.0 + eps * s > 0.0
    expected = _mp_oracle(diag, eps, v)
    got = logdet_rankone_delta_scalar(diag, eps, v)
    _assert_close(got, expected, "negative-eps")
    assert got < 0.0 and expected < 0.0


def test_large_perturbation_regime():
    rng = np.random.default_rng(7)
    for i in range(20):
        k = int(rng.integers(1, 8))
        diag = rng.uniform(0.2, 8.0, k)
        v = rng.uniform(-2, 2, k)
        eps = float(rng.uniform(0.01, 0.1))
        expected = _mp_oracle(diag, eps, v)
        got = float(logdet_rankone_delta(diag, eps, v))
        _assert_close(got, expected, f"large-random-{i}")


def test_random_batch_matches_oracle_rowwise():
    rng = np.random.default_rng(99)
    n, k = 37, 5
    diag = 10.0 ** rng.uniform(-0.5, 0.5, (n, k)) * rng.uniform(0.4, 4.0, (n, k))
    u = rng.uniform(-2, 2, (n, k))
    eps = np.ldexp(np.ones(n), rng.integers(-50, -40, n))
    got = logdet_rankone_delta(diag, eps, u)
    for i in range(n):
        expected = _mp_oracle(diag[i], float(eps[i]), u[i])
        _assert_close(float(got[i]), expected, f"batch-row-{i}")


def test_shape_and_broadcasting():
    diag = np.zeros((410, 5)) + np.array([0.5, 1.0, 2.0, 3.0, 4.0])
    u = np.ones((410, 5))
    eps = np.full(410, 1e-15)
    got = logdet_rankone_delta(diag, eps, u)
    assert got.shape == (410,)
    # scalar epsilon broadcasting over a batch
    got2 = logdet_rankone_delta(diag, 1e-15, u)
    assert got2.shape == (410,)
    np.testing.assert_allclose(got, got2, rtol=1e-15)
    # single group returns a scalar-like 0-d array
    single = logdet_rankone_delta(diag[0], 1e-15, u[0])
    assert np.ndim(single) == 0


def test_input_validation():
    try:
        logdet_rankone_delta(np.array([1.0, 2.0]), np.array([1.0]), np.array([1.0]))
    except ValueError:
        pass
    else:
        raise AssertionError("shape mismatch must raise ValueError")
    try:
        logdet_rankone_delta(np.array([1.0, -2.0]), 1.0, np.array([1.0, 1.0]))
    except ValueError:
        pass
    else:
        raise AssertionError("non-positive diagonal must raise ValueError")


def run_all(verbose: bool = True):
    tests = [(name, obj) for name, obj in sorted(globals().items())
             if name.startswith("test_") and callable(obj)]
    passed = 0
    failures = []
    for name, fn in tests:
        try:
            fn()
        except Exception:  # noqa: BLE001 - report all failures to the entry point
            failures.append((name, traceback.format_exc()))
            if verbose:
                print(f"[FAIL] {name}")
                print(traceback.format_exc())
        else:
            passed += 1
            if verbose:
                print(f"[PASS] {name}")
    if verbose:
        print(f"\ntest_s25_solver: {passed}/{len(tests)} passed")
    return {"total": len(tests), "passed": passed, "failures": failures}


if __name__ == "__main__":
    result = run_all()
    raise SystemExit(1 if result["failures"] else 0)
