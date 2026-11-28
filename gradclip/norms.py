"""Overflow-safe norm and clipping-coefficient computation.

The global norm is defined as the Euclidean norm of the *synthesized* values
(local contributions summed per logical element first).  Squaring a finite
double can overflow, so the norm is accumulated in a scaled space:
``norm = scale * sqrt(sum((v / scale) ** 2))``.  The clipping coefficient is
derived in the same scaled space, so a norm that exceeds ``float``'s range
still yields a meaningful coefficient instead of a spurious ``0.0``.
"""

from __future__ import annotations

import math
import sys
from typing import Iterable

__all__ = ["exact_sum", "norm_and_coefficient"]

_FLOAT_MAX = sys.float_info.max


def exact_sum(values: Iterable[float]) -> float:
    """Correctly rounded sum that survives intermediate overflow.

    ``math.fsum`` raises ``OverflowError`` when a partial sum leaves the
    double range even if the exact total is representable (for example
    ``[1e308, 1e308, -1e308]``).  Summing ratios in ``[-1, 1]`` first keeps the
    accumulator bounded; only a genuinely unrepresentable total can still
    overflow, and that is reported as ``inf`` for the caller to reject.
    """
    values = [float(value) for value in values]
    scale = max((abs(value) for value in values), default=0.0)
    if scale == 0.0:
        return 0.0
    total = math.fsum(value / scale for value in values)
    return scale * total


def norm_and_coefficient(
    values: Iterable[float], clip_norm: float
) -> tuple[float, float]:
    """Return ``(global_norm, coefficient)`` for synthesized gradient values.

    ``coefficient`` is ``min(1.0, clip_norm / global_norm)``, and ``1.0`` when
    the norm is zero.  ``global_norm`` may legitimately be ``inf`` when the
    true norm overflows; the coefficient stays finite and correct in that case.
    """
    magnitudes = [abs(float(value)) for value in values]
    scale = max(magnitudes, default=0.0)
    if scale == 0.0:
        return 0.0, 1.0

    # Each ratio is <= 1, so squaring cannot overflow and the sum is bounded
    # by the number of elements.  fsum gives a correctly rounded total.
    root = math.sqrt(math.fsum((value / scale) ** 2 for value in magnitudes))
    norm = scale * root

    # Compute the ratio without forming the possibly-overflowing norm.  Both
    # operands are finite; the division may still overflow when clip_norm is
    # near float max and scale is tiny, which correctly means "no clipping".
    ratio = (clip_norm / scale) / root
    if ratio >= 1.0:
        coefficient = 1.0
    else:
        coefficient = ratio

    if norm > _FLOAT_MAX:  # pragma: no cover - float() already yields inf
        norm = math.inf
    return norm, coefficient
