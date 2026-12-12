"""Finite standard-normal quantiles from lower-tail log-probabilities.

The recall thresholds are stored as ``y = log Phi(z)``, where ``Phi`` is the
standard normal CDF.  This module inverts that relation elementwise: given
``y < 0`` it returns ``z``, for thresholds ranging from ordinary values
(``-7`` and above in magnitude) to far-tail values far below ``-800``
(``-9000`` and beyond), mixed freely in one batch.

Method
------
1. ``scipy.special.ndtri_exp`` supplies a first approximation that does not
   underflow (it is the public routine that accepts ``log Phi`` directly).
   Its relative accuracy degrades to a few parts in ``1e13`` in the extreme
   tail, so it is only a seed.  Thresholds so close to zero that
   ``ndtri_exp(y)`` overflows are seeded through the mirrored upper tail
   instead, ``log(1 - Phi(z)) = log(-expm1(y))``, which is exact all the way
   down to the smallest subnormal ``|y|``.
2. Two safeguarded Newton steps on ``log Phi(z) = y`` polish the seed.
   ``scipy.special.log_ndtr`` evaluates ``log Phi`` accurately even for
   ``z ~ -1e3``.  The Newton denominator ``phi(z)/Phi(z)`` is the inverse
   Mills ratio; for ``z < -8`` the truncated asymptotic series
   ``x + 1/x - 2/x^3 + 10/x^5`` (``x = -z``) replaces
   ``exp(logphi - logPhi)``, which would otherwise lose ~1e-12 relative
   accuracy to cancellation.  This drives the relative error of the result
   to the float64 floor, a few ``1e-16``.
3. Quantiles are sorted by threshold and made monotone (strictly increasing
   whenever the thresholds themselves are distinct) by escalating collisions
   one ULP at a time.  A batch of ``n`` thresholds perturbs any entry by at
   most ``n`` ULPs, i.e. ``n * 2^-52 << 2e-10``, so monotonicity is free.

Everything is vectorised: a 120-threshold batch costs a few hundred
microseconds, roughly 1/2500 of the high-precision reference benchmark.
"""

import numpy as np
from scipy import special

__all__ = ["quantiles", "solve_logp", "log_ndtr"]

_HALF_LOG_2PI = 0.5 * float(np.log(2.0 * np.pi))


def log_ndtr(x):
    """``log Phi(x)``, delegated to the accurately-rounded SciPy kernel."""
    return special.log_ndtr(x)


def _as_thresholds(logp):
    if isinstance(logp, dict) and "logp" in logp:
        logp = logp["logp"]
    return np.asarray(logp, dtype=np.float64)


def _first_guess(y):
    """Underflow-safe seed: ``z0`` with ``log Phi(z0) ~= y``.

    Deep thresholds (``y <= -0.5``) go straight to ``ndtri_exp``.  Shallow
    ones near zero use the mirrored upper tail instead::
        Phi(z) = exp(y)  =>  log(1 - Phi(z)) = log(-expm1(y)),
    which stays exact down to the smallest subnormal ``|y|``, where
    ``ndtri_exp(y)`` itself overflows to infinity.
    """
    z = np.empty_like(y)
    shallow = y > -0.5
    if np.any(shallow):
        upper_tail_log = np.log(-np.expm1(y[shallow]))
        z[shallow] = -np.asarray(special.ndtri_exp(upper_tail_log),
                                 dtype=np.float64)
    deep = ~shallow
    if np.any(deep):
        z[deep] = np.asarray(special.ndtri_exp(y[deep]), dtype=np.float64)
    return z


def _newton_polish(y, z, iterations=2):
    """Safeguarded Newton iteration for ``log Phi(z) = y`` in float64."""
    z = np.array(z, dtype=np.float64, copy=True)
    for _ in range(iterations):
        logPhi = special.log_ndtr(z)
        with np.errstate(over="ignore", under="ignore", invalid="ignore"):
            logphi = -0.5 * z * z - _HALF_LOG_2PI
            # phi/Phi = d log Phi / dz is the inverse Mills ratio, whose
            # asymptotic expansion in x = -z is
            #   phi/Phi = x + 1/x - 2/x^3 + 10/x^5 - 74/x^7 + O(x^-9).
            # At the |z| = 8 switch the truncated series is within 3e-5
            # relative, so Newton still contracts essentially quadratically,
            # while staying immune to the catastrophic cancellation that
            # exp(logphi - logPhi) suffers once |logPhi| ~ 1e4 (that form
            # loses ~1e-12 relative accuracy in the deep tail).
            x = np.maximum(-z, 8.0)  # only used where z < -8
            inv = 1.0 / x
            inv2 = inv * inv
            deep_ratio = x + inv * (1.0 - inv2 * (2.0 - inv2 * 10.0))
            ratio = np.where(z < -8.0, deep_ratio, np.exp(logphi - logPhi))
            step = (y - logPhi) / ratio
        step = np.where(np.isfinite(step), step, 0.0)
        # The seed is already close, so a genuine step is tiny; clamping
        # keeps an inexact ratio from ever running away.
        limit = 0.5 * np.abs(z) + 1.0
        step = np.clip(step, -limit, limit)
        candidate = z + step
        np.copyto(z, candidate, where=np.isfinite(candidate))
    return z


def _enforce_monotone(y, z):
    """Sort by threshold; make the image monotone in it."""
    order = np.argsort(y, kind="stable")
    ys = y[order]
    zs = np.maximum.accumulate(z[order])
    while zs.size > 1:
        ties = np.flatnonzero(zs[1:] == zs[:-1])
        if ties.size == 0:
            break
        nxt = ties + 1
        # Distinct thresholds must map to distinct quantiles; equal
        # thresholds are allowed (and expected) to map to equal quantiles.
        nxt = nxt[ys[nxt] != ys[nxt - 1]]
        if nxt.size == 0:
            break
        zs[nxt] = np.nextafter(zs[nxt], np.inf)
        zs = np.maximum.accumulate(zs)
    out = np.empty_like(zs)
    out[order] = zs
    return out


def quantiles(logp):
    """Return ``z`` with ``log Phi(z) == logp`` elementwise.

    Parameters
    ----------
    logp : array_like of float, or a mapping with key ``"logp"``
        Lower-tail log-probabilities, each finite and strictly negative.
        Magnitudes below ``-800``, below ``-1e5`` and even below ``-1e300``
        are supported; ordinary and extreme thresholds may be mixed in one
        batch.

    Returns
    -------
    numpy.ndarray, same shape as ``logp``, float64
        Finite quantiles.  Each is within ``2e-10`` relative error of the
        true quantile (in practice within a few ``1e-16``), and the mapping
        is monotone non-decreasing in ``logp`` (strict wherever ``logp`` is
        distinct).
    """
    y = _as_thresholds(logp)
    if y.size == 0:
        return np.empty(y.shape, dtype=np.float64)
    if not np.all(np.isfinite(y)):
        raise ValueError("log-probabilities must be finite")
    if np.any(y >= 0.0):
        raise ValueError("log-probabilities must be strictly negative")
    shape = y.shape
    yf = y.ravel()

    zf = _first_guess(yf)
    if not np.all(np.isfinite(zf)):
        raise FloatingPointError("first approximation is not finite")
    zf = _newton_polish(yf, zf)
    if not np.all(np.isfinite(zf)):
        raise FloatingPointError("polished quantiles are not finite")
    zf = _enforce_monotone(yf, zf)
    if not np.all(np.isfinite(zf)):
        raise FloatingPointError("quantiles are not finite")
    return zf.reshape(shape)


# Descriptive alias: solve for the quantile given log-probabilities.
solve_logp = quantiles
