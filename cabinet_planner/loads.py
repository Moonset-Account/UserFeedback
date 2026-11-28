"""Exact decimal arithmetic for load and capacity values.

Every power and capacity value in this package is a :class:`fractions.Fraction`.
Sums and comparisons such as ``total <= limit`` are therefore exact: no binary
floating point rounding can make a load that sits exactly at its limit appear
to be over it (or to be under it when it is over).  Values are parsed from the
decimal text of the user data, so ``"1.1"`` means exactly 11/10.

A :class:`float` is accepted as well, but is read through its shortest decimal
``repr`` (``repr(1.1) == '1.1'``) rather than through its binary value, so that
a scenario written with ``1.1`` in Python means 11/10 and not
1.1000000000000000888...
"""

from __future__ import annotations

import re
from fractions import Fraction

#: A plain decimal literal: optional sign, digits, at most one decimal point.
_DECIMAL_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")

ZERO = Fraction(0)


class LoadValueError(ValueError):
    """Raised when a load or capacity value is not an exact decimal quantity."""


def parse_decimal(value: object, field: str = "value") -> Fraction:
    """Convert *value* to an exact :class:`Fraction`.

    Accepted: :class:`Fraction`, :class:`int`, decimal :class:`str`, and
    :class:`float` (via its shortest decimal ``repr``).  ``bool`` is rejected:
    it is an ``int`` subclass but never a power value.
    """
    if isinstance(value, bool):
        raise LoadValueError(f"{field}: booleans are not power values")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise LoadValueError(f"{field}: {value!r} is not a finite quantity")
        return parse_decimal(repr(value), field)
    if isinstance(value, str):
        text = value.strip()
        if not _DECIMAL_RE.fullmatch(text):
            raise LoadValueError(f"{field}: {value!r} is not a decimal quantity")
        return Fraction(text)
    raise LoadValueError(f"{field}: unsupported type {type(value).__name__}")


def parse_non_negative(value: object, field: str = "value") -> Fraction:
    """Parse *value* and require ``>= 0``."""
    qty = parse_decimal(value, field)
    if qty < 0:
        raise LoadValueError(f"{field}: {value!r} must be non-negative")
    return qty


def format_quantity(qty: Fraction) -> str:
    """Render an exact quantity without hiding any rounding.

    Integers print without a decimal point, terminating expansions print in
    full decimal, and anything else prints as ``numerator/denominator``.
    """
    if qty.denominator == 1:
        return str(qty.numerator)
    reduced = qty.denominator
    twos = fives = 0
    while reduced % 2 == 0:
        reduced //= 2
        twos += 1
    while reduced % 5 == 0:
        reduced //= 5
        fives += 1
    if reduced != 1:
        return f"{qty.numerator}/{qty.denominator}"
    places = max(twos, fives)
    scaled = qty * (10**places)
    digits = str(abs(scaled.numerator)).rjust(places + 1, "0")
    sign = "-" if qty < 0 else ""
    if places == 0:
        return f"{sign}{digits}"
    return f"{sign}{digits[:-places]}.{digits[-places:]}"


__all__ = [
    "LoadValueError",
    "ZERO",
    "format_quantity",
    "parse_decimal",
    "parse_non_negative",
]
