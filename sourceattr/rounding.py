"""Exact integer rounding rules operating on :class:`fractions.Fraction`.

No floating point is used anywhere: every value is an exact rational, so the
tie-breaking rules are exact even for values such as ``-11 / 2``.
"""

from __future__ import annotations

from fractions import Fraction

__all__ = ["ROUNDERS", "round_value", "Rounding"]

#: Name of the default rounding rule ("half to even", a.k.a. banker's rounding).
Rounding = str

ROUND_FLOOR = "floor"
ROUND_CEIL = "ceil"
ROUND_TRUNC = "trunc"
ROUND_HALF_UP = "half_up"
ROUND_HALF_EVEN = "half_even"

_ROUNDING_NAMES = frozenset(
    {ROUND_FLOOR, ROUND_CEIL, ROUND_TRUNC, ROUND_HALF_UP, ROUND_HALF_EVEN}
)


def _round_floor(value: Fraction) -> int:
    return value.numerator // value.denominator


def _round_ceil(value: Fraction) -> int:
    return -((-value.numerator) // value.denominator)


def _round_trunc(value: Fraction) -> int:
    q, r = divmod(value.numerator, value.denominator)
    return q if r == 0 or value >= 0 else q + 1


def _round_half_up(value: Fraction) -> int:
    """Round to the nearest integer; ties go away from zero."""
    sign = -1 if value < 0 else 1
    q, r = divmod(abs(value.numerator), value.denominator)
    twice_r = 2 * r
    if twice_r > value.denominator:
        return sign * (q + 1)
    if twice_r < value.denominator:
        return sign * q
    # Exact tie: away from zero.
    return sign * (q + 1)


def _round_half_even(value: Fraction) -> int:
    """Round to the nearest integer; ties go to the even integer."""
    q, r = divmod(abs(value.numerator), value.denominator)
    twice_r = 2 * r
    if twice_r > value.denominator:
        candidate_up = True
    elif twice_r < value.denominator:
        candidate_up = False
    else:
        # Exact tie between -q-1/-q or q/q+1: choose the even final integer.
        candidate_up = (q % 2 == 1)
    magnitude = q + (1 if candidate_up else 0)
    return -magnitude if value < 0 else magnitude


ROUNDERS = {
    ROUND_FLOOR: _round_floor,
    ROUND_CEIL: _round_ceil,
    ROUND_TRUNC: _round_trunc,
    ROUND_HALF_UP: _round_half_up,
    ROUND_HALF_EVEN: _round_half_even,
}


def round_value(value: Fraction, rule: str = ROUND_HALF_EVEN) -> int:
    """Apply an integer rounding ``rule`` to an exact rational ``value``.

    Supported rules (all exact, no float involved):

    * ``"floor"``      -- greatest integer ``<= value``
    * ``"ceil"``       -- least integer ``>= value``
    * ``"trunc"``      -- round toward zero
    * ``"half_up"``    -- nearest integer, ties away from zero
    * ``"half_even"``  -- nearest integer, ties to even (default)
    """
    try:
        fn = ROUNDERS[rule]
    except KeyError:
        raise ValueError(
            f"unknown rounding rule {rule!r}; expected one of "
            f"{sorted(ROUNDERS)}"
        ) from None
    return fn(value)
