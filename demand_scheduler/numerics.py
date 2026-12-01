"""Exact numeric helpers.

The scheduler optimises discrete battery actions against decimal tariffs and
loads.  All money/energy arithmetic inside the solver uses
:class:`fractions.Fraction` so that two candidate policies can be compared
exactly (no floating-point tie/order surprises in the minimax DP).  Floats
entering the public API are converted through their decimal spelling
(``Fraction(str(x))``), which preserves the value a user typed.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Union

Number = Union[int, float, str, Fraction]


def F(value: Number) -> Fraction:
    """Convert a public numeric input to an exact :class:`Fraction`."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):  # pragma: no cover - defensive
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError(f"numeric input must be finite, got {value!r}")
        return Fraction(str(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("empty numeric string")
        return Fraction(text)
    raise TypeError(f"unsupported numeric type {type(value)!r}: {value!r}")


def fmt(value: object, digits: int = 3) -> str:
    """Human-readable formatting for report tables."""
    if value is None:
        return "-"
    if isinstance(value, Fraction):
        if value.denominator == 1:
            return str(value.numerator)
        return f"{float(value):.{digits}f}"
    if isinstance(value, (int, float)):
        return f"{float(value):.{digits}f}"
    return str(value)
