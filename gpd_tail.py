"""Generalized Pareto (GPD) tail calibration.

For a GPD with shape ``k`` and positive scale ``sigma`` the survival
function is::

    S(x) = (1 + k * x / sigma) ** (-1 / k)      for k != 0
    S(x) = exp(-x / sigma)                      for k == 0

on the support ``x >= 0`` (and ``x < -sigma / k`` when ``k < 0``).

``tail_threshold`` inverts ``S`` at ``p = exp(log_survival)`` and returns
the corresponding threshold::

    x = sigma * expm1(-k * log_survival) / k    for k != 0
    x = -sigma * log_survival                   for k == 0

The expression is evaluated in double precision.  ``expm1`` keeps full
relative accuracy when the exponent is small (shape zero or close to it),
and for ``k > 0`` and very negative log-survival probabilities there is no
cancellation.  For ``k < 0`` the result approaches the upper end of the
support ``-sigma / k``; when the exponent saturates (``1 - exp(...)``
rounds to one) the result is pinned a few ulps inside the support so that
the returned threshold always remains in the distribution's support
domain.
"""

from __future__ import annotations

import numpy as np

__all__ = ["tail_threshold"]

# Relative distance kept below the upper support bound for k < 0.  The
# underlying value is within one ulp of the bound in the saturated regime,
# so this costs at most a handful of ulps of relative accuracy while
# guaranteeing 1 + k * x / sigma > 0 in exact arithmetic.
_SUPPORT_RELAX = 1e-15


def tail_threshold(shape, scale, log_survival):
    """Return the GPD threshold whose log-survival probability is given.

    Parameters
    ----------
    shape : array_like
        GPD shape parameter ``k``.  May be zero, near zero (either sign),
        negative or positive.
    scale : array_like
        GPD scale ``sigma``; must be strictly positive.
    log_survival : array_like
        Natural logarithm of the survival probability ``P(X > x)``, i.e. a
        non-positive value (may be as low as -700).

    Returns
    -------
    numpy.ndarray or float
        Threshold(s) ``x`` with ``P(X > x) = exp(log_survival)``.  A float
        is returned for scalar inputs, otherwise an array broadcast to the
        common input shape.
    """
    k = np.asarray(shape, dtype=np.float64)
    sigma = np.asarray(scale, dtype=np.float64)
    logp = np.asarray(log_survival, dtype=np.float64)
    if k.shape != sigma.shape or k.shape != logp.shape:
        k, sigma, logp = np.broadcast_arrays(k, sigma, logp)

    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        # x = sigma * expm1(-k * logp) / k, with the k == 0 limit handled
        # separately.  expm1 is accurate for arguments of either sign.
        out = sigma * (np.expm1(-k * logp) / k)

        zero = k == 0.0
        if zero.any():
            out = np.where(zero, -sigma * logp, out)

        negative = k < 0.0
        if negative.any():
            # Upper support bound -sigma / k (positive for k < 0).  Stay a
            # few ulps inside it; elsewhere the minimum is a no-op.
            cap = np.where(negative, (-sigma / k) * (1.0 - _SUPPORT_RELAX), np.inf)
            np.minimum(out, cap, out=out)

    if out.ndim == 0:
        return float(out)
    return out
