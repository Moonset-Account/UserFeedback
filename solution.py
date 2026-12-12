"""Fast vectorized second-order response for the calibrated masked log-normalizer.

Problem (see B15.py for the row-by-row PyTorch reference):

    For one request row i let ``x_ij`` be the score of class ``j``, ``T_i > 0``
    its temperature, ``m_ij`` a boolean validity mask and ``v_ij`` the
    perturbation direction.  The scalar being differentiated is the
    temperature-calibrated, mask-restricted log-normalization

        f_i(z) = log sum_{j: m_ij} exp(z_ij / T_i).

    The required per-row result is the Hessian-vector product ``H f_i(x) v``;
    components belonging to masked classes are exactly zero.

Let

        p_ij = exp(x_ij / T_i) / sum_{k: m_ik} exp(x_ik / T_i)   (m_ij True)
        p_ij = 0                                                  (m_ij False)

be the calibrated softmax weights.  Differentiating twice gives the closed
form used here::

        (H f_i(x) v)_ij = m_ij * p_ij / T_i**2 *
                          (v_ij - sum_k p_ik * v_ik).

The implementation evaluates this for every row at once with float64 NumPy
ops (no per-row autograd), uses max-shifted exponentials for stability and
explicitly zeros masked components.  It accepts NumPy arrays or CPU PyTorch
tensors and returns a float64 NumPy array of shape ``(n, w)``.
"""

from __future__ import annotations

import numpy as np

__all__ = ["second_order_response", "calibrated_hvp"]


def _to_numpy(value):
    # Accept CPU (or moved) torch tensors without importing torch here.
    if hasattr(value, "detach") and hasattr(value, "numpy"):
        return value.detach().cpu().numpy()
    return value


def _as_float64(value, name: str) -> np.ndarray:
    arr = np.asarray(_to_numpy(value), dtype=np.float64)
    if arr.ndim != 2:
        raise ValueError(f"{name} must be 2-D with shape (n_rows, n_classes), got {arr.shape}")
    return arr


def second_order_response(scores, temperature, mask, direction):
    """Return the masked log-normalizer Hessian-vector product for a batch.

    Parameters
    ----------
    scores : array-like, shape ``(n, w)``, float
        Per-class scores ``x``.
    temperature : array-like, shape ``(n,)`` or ``(n, 1)``, float
        Per-row calibration temperature (must be strictly positive).
    mask : array-like, shape ``(n, w)``, bool
        ``True`` marks valid classes.  Every row needs at least one valid
        class for the log-normalizer to be finite.
    direction : array-like, shape ``(n, w)``, float
        Perturbation direction ``v``.

    Returns
    -------
    numpy.ndarray, shape ``(n, w)``, float64
        The second-order response vector; masked components are exact zero.
    """
    x = _as_float64(scores, "scores")
    v = _as_float64(direction, "direction")
    m = np.asarray(_to_numpy(mask), dtype=bool)
    t = np.asarray(_to_numpy(temperature), dtype=np.float64)

    n, w = x.shape
    if v.shape != (n, w):
        raise ValueError(f"direction shape {v.shape} does not match scores {x.shape}")
    if m.shape != (n, w):
        raise ValueError(f"mask shape {m.shape} does not match scores {x.shape}")
    if t.size != n:
        raise ValueError(f"temperature must have one value per row ({n}), got {t.shape}")
    t = t.reshape(n, 1)
    if np.any(~np.isfinite(t)) or np.any(t <= 0.0):
        raise ValueError("temperature must be finite and strictly positive")
    if not np.any(m, axis=1).all():
        raise ValueError("every row must contain at least one valid (masked) class")

    # Calibrated logits; masked entries are removed from the softmax entirely.
    logits = x / t
    masked_logits = np.where(m, logits, -np.inf)

    # Max-shift keeps exp() overflow-free even for very large calibrated logits.
    row_max = masked_logits.max(axis=1, keepdims=True)
    exp_shifted = np.exp(masked_logits - row_max)
    p = exp_shifted / exp_shifted.sum(axis=1, keepdims=True)

    # Row-wise expectation of the direction under the calibrated softmax.
    mean_direction = np.sum(p * v, axis=1, keepdims=True)

    response = (p / (t * t)) * (v - mean_direction)

    # Masked classes have no dependence on their own score; force exact zeros.
    return np.where(m, response, 0.0)


# Descriptive alias.
calibrated_hvp = second_order_response
