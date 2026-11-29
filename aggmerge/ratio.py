"""Exact rational arithmetic and signed bit-width rules.

A local partition contributes a *weighted sum* ``s`` and a *weight* ``w``;
its value is the rational number ``s / w``.  Merging two partitions adds the
weighted sums and the weights, so every intermediate aggregation is again a
rational ``sum(s) / sum(w)``.  All arithmetic in this package is exact
(``fractions.Fraction`` / Python integers); no float ever enters the pipeline.

Width convention
----------------
``signed_bit_width(n)`` is the minimum number of bits of a two's-complement
field that holds ``n``::

    0        -> 1
    127      -> 8      (8-bit signed range is -128..127)
    128      -> 9
    -128     -> 8
    -129     -> 9

A reduced ratio ``num/den`` (``den > 0``, ``gcd(num, den) == 1``) fits a field
of ``bits`` bits when both ``num`` and ``den`` do, so a single width budget
describes the whole stored pair.  Reduction happens *before* the width check:
``2/4`` is stored and measured as ``1/2``.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Tuple

__all__ = [
    "RatioError",
    "ZeroWeightError",
    "RoundingError",
    "ROUNDING_MODES",
    "signed_bit_width",
    "normalize",
    "ratio_width",
    "ratio_value",
    "round_to_grid",
]

ROUNDING_MODES: Tuple[str, ...] = (
    "half_even",
    "half_away_from_zero",
    "half_toward_zero",
    "toward_zero",
    "away_from_zero",
    "floor",
    "ceiling",
)

_HALF = Fraction(1, 2)


class RatioError(ValueError):
    """Invalid weighted-ratio input."""


class ZeroWeightError(RatioError):
    """A weighted ratio with a zero denominator was requested."""


class RoundingError(ValueError):
    """Invalid target-rounding specification."""


def _require_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    return value


def _require_exact(value: object, name: str) -> Fraction:
    """Coerce an int/Fraction to Fraction; reject floats (non-exact input)."""

    if isinstance(value, bool):
        raise TypeError(f"{name} must be an int or Fraction, not bool")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    raise TypeError(
        f"{name} must be an int or Fraction for exact arithmetic, "
        f"got {type(value).__name__}"
    )


def signed_bit_width(value: int) -> int:
    """Minimum two's-complement width able to store ``value`` exactly."""

    _require_int(value, "value")
    if value >= 0:
        return value.bit_length() + 1
    return (~value).bit_length() + 1


def normalize(weighted_sum: int, weight: int) -> Tuple[int, int]:
    """Reduce ``weighted_sum / weight`` to canonical ``(num, den)``.

    The result satisfies ``den > 0`` and ``gcd(num, den) == 1``.  A zero
    weight has no ratio at all and raises :class:`ZeroWeightError`.
    """

    _require_int(weighted_sum, "weighted_sum")
    _require_int(weight, "weight")
    if weight == 0:
        raise ZeroWeightError(
            "weight is zero: the weighted ratio is undefined (no value)"
        )
    divisor = math.gcd(weighted_sum, weight)  # always non-negative
    num, den = weighted_sum // divisor, weight // divisor
    if den < 0:
        num, den = -num, -den
    return num, den


def ratio_width(weighted_sum: int, weight: int) -> int:
    """Width of the *reduced* ratio (common factors cancelled first)."""

    num, den = normalize(weighted_sum, weight)
    return max(signed_bit_width(num), signed_bit_width(den))


def ratio_value(weighted_sum: int, weight: int) -> Fraction:
    """Exact value of a local or merged weighted ratio."""

    num, den = normalize(weighted_sum, weight)
    return Fraction(num, den)


def _round_quotient(value: Fraction, mode: str) -> int:
    """Round the exact rational ``value`` to an integer by ``mode``."""

    low = value.numerator // value.denominator
    high = -((-value.numerator) // value.denominator)
    if low == high:
        return low
    if mode == "floor":
        return low
    if mode == "ceiling":
        return high
    if mode == "toward_zero":
        return high if value < 0 else low
    if mode == "away_from_zero":
        return low if value < 0 else high

    remainder = value - low  # 0 <= remainder < 1
    if remainder < _HALF:
        return low
    if remainder > _HALF:
        return high
    if mode == "half_even":
        return low if low % 2 == 0 else high
    if mode == "half_away_from_zero":
        return high if value > 0 else low
    if mode == "half_toward_zero":
        return low if value > 0 else high
    raise RoundingError(f"unknown rounding mode: {mode!r}")  # pragma: no cover


def round_to_grid(
    value: Fraction,
    quantum: Fraction = Fraction(1),
    mode: str = "half_even",
) -> Fraction:
    """Round ``value`` to the nearest multiple of the positive ``quantum``.

    This is the *only* rounding step of the pipeline: it is applied once, to
    the exact aggregate, never to an intermediate merge result.
    """

    if mode not in ROUNDING_MODES:
        raise RoundingError(
            f"unknown rounding mode {mode!r}; expected one of {ROUNDING_MODES}"
        )
    exact_value = _require_exact(value, "value")
    exact_quantum = _require_exact(quantum, "quantum")
    if exact_quantum <= 0:
        raise RoundingError("quantum must be positive")
    steps = exact_value / exact_quantum
    return Fraction(_round_quotient(steps, mode)) * exact_quantum
