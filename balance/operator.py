"""The mergeable segment summary.

Every record (and every concatenation of records) is represented by a saturated
affine map on the integers::

    f(x) = clamp(sign * x + c, lo, hi),   sign in {+1, -1}

The three legal record kinds produce such a map directly:

* ``{"op": "add",   "c": c, "lo": lo, "hi": hi}`` -> ``f(x) = clamp(x + c, lo, hi)``
* ``{"op": "sub",   "c": c, "lo": lo, "hi": hi}`` -> ``f(x) = clamp(c - x, lo, hi)``
* ``{"op": "reset", "c": c, "lo": lo, "hi": hi}`` -> ``f(x) = clamp(c, lo, hi)``

Concatenation of two saturated affine maps is again a saturated affine map, so
the summaries form a monoid and segment-tree nodes only exchange summaries.
"""

from typing import Any, Mapping, Optional, Union

from .infinity import INF, NEG_INF, Infinity
from .interval import EMPTY_INTERVAL, IntegerInterval

Number = Union[int, Infinity]


def _clamp(value: Number, lo: Number, hi: Number) -> Number:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


class Summary(tuple):
    """Immutable 5-tuple ``(sign, c, lo, hi)`` describing ``clamp(sign*x+c, lo, hi)``."""

    __slots__ = ()

    def __new__(cls, sign: int, c: int, lo: Number, hi: Number):
        if sign not in (1, -1):
            raise ValueError(f"sign must be +1 or -1, got {sign!r}")
        if not isinstance(c, int) or isinstance(c, bool):
            raise TypeError("c must be an int")
        if not isinstance(lo, (int, Infinity)) or isinstance(lo, bool):
            raise TypeError("lo must be an int or an infinity sentinel")
        if not isinstance(hi, (int, Infinity)) or isinstance(hi, bool):
            raise TypeError("hi must be an int or an infinity sentinel")
        if lo > hi:
            raise ValueError(f"inverted clamp bounds [{lo}, {hi}]")
        return super().__new__(cls, (sign, c, lo, hi))

    # -- tuple fields under readable names --------------------------------
    @property
    def sign(self) -> int:
        return self[0]

    @property
    def c(self) -> int:
        return self[1]

    @property
    def lo(self) -> Number:
        return self[2]

    @property
    def hi(self) -> Number:
        return self[3]

    @property
    def is_identity(self) -> bool:
        return self == IDENTITY

    def __repr__(self) -> str:
        return f"Summary(sign={self[0]}, c={self[1]}, lo={self[2]!r}, hi={self[3]!r})"


IDENTITY = Summary(1, 0, NEG_INF, INF)


def identity() -> Summary:
    """Return the empty-segment summary (the monoid unit)."""

    return IDENTITY


# ----------------------------------------------------------------------
# Leaf construction
# ----------------------------------------------------------------------
def _check_bounds(lo: int, hi: int) -> None:
    if not isinstance(lo, int) or isinstance(lo, bool):
        raise TypeError("lo must be an int")
    if not isinstance(hi, int) or isinstance(hi, bool):
        raise TypeError("hi must be an int")
    if lo > hi:
        raise ValueError(f"inverted clamp bounds [{lo}, {hi}]")


def leaf_summary(row: Mapping[str, Any]) -> Summary:
    """Build the summary of a single record.

    Supported record shapes (all arithmetic stays on arbitrary precision
    :class:`int` values)::

        {"op": "add",   "c": int, "lo": int, "hi": int}
        {"op": "sub",   "c": int, "lo": int, "hi": int}
        {"op": "reset", "c": int, "lo": int, "hi": int}
    """

    if not isinstance(row, Mapping):
        raise TypeError("row must be a mapping")
    op = row.get("op")
    try:
        c = row["c"]
        lo = row["lo"]
        hi = row["hi"]
    except KeyError as exc:
        raise ValueError(f"row is missing field {exc.args[0]!r}") from exc
    if not isinstance(c, int) or isinstance(c, bool):
        raise TypeError("row field 'c' must be an int")
    _check_bounds(lo, hi)

    if op == "add":
        return Summary(1, c, lo, hi)
    if op == "sub":
        return Summary(-1, c, lo, hi)
    if op == "reset":
        constant = _clamp(c, lo, hi)
        # A constant map: the whole image is the single point `constant`.
        return Summary(1, constant, constant, constant)
    raise ValueError(f"unknown op {op!r}; expected 'add', 'sub' or 'reset'")


# ----------------------------------------------------------------------
# Monoid concatenation
# ----------------------------------------------------------------------
def concat(left: Summary, right: Summary) -> Summary:
    """Merge summaries of two adjacent segments.

    ``concat(A, B)`` describes running segment ``A`` first and then segment
    ``B``, i.e. ``B(A(x))``.  Merging only touches the two summaries; no row of
    either segment is inspected.
    """

    if not isinstance(left, Summary) or not isinstance(right, Summary):
        raise TypeError("concat expects Summary instances")
    if left is IDENTITY or left == IDENTITY:
        return right
    if right is IDENTITY or right == IDENTITY:
        return left

    new_sign = left.sign * right.sign
    new_c = right.sign * left.c + right.c

    # Range of t = right.sign * y + right.c for y in [left.lo, left.hi].
    if right.sign == 1:
        t_lo = right.c + left.lo
        t_hi = right.c + left.hi
    else:
        t_lo = right.c - left.hi
        t_hi = right.c - left.lo
    new_lo = _clamp(t_lo, right.lo, right.hi)
    new_hi = _clamp(t_hi, right.lo, right.hi)
    return Summary(new_sign, new_c, new_lo, new_hi)


# ----------------------------------------------------------------------
# Forward evaluation
# ----------------------------------------------------------------------
def evaluate(summary: Summary, x: int) -> int:
    """Apply a segment summary to one integer start value."""

    if not isinstance(summary, Summary):
        raise TypeError("summary must be a Summary")
    if not isinstance(x, int) or isinstance(x, bool):
        raise TypeError("start value x must be an int")
    return _clamp(summary.sign * x + summary.c, summary.lo, summary.hi)


# ----------------------------------------------------------------------
# Reverse lookup
# ----------------------------------------------------------------------
def preimage(
    summary: Summary,
    target_lo: int,
    target_hi: int,
    domain: Optional[IntegerInterval] = None,
):
    """Return all integer start values whose output lands in ``[target_lo, target_hi]``.

    Because the map is monotone (non-decreasing for ``sign == 1``,
    non-increasing for ``sign == -1``) the answer is always one contiguous
    :class:`IntegerInterval`, or :data:`balance.EMPTY_INTERVAL`.  Unbounded
    intervals are returned verbatim, including the runs of inputs that merely
    saturate onto ``summary.lo`` / ``summary.hi``.

    ``domain`` optionally restricts the legal starts (e.g. a fixed-point
    register range); without it every integer is a legal starting value.
    """

    if not isinstance(summary, Summary):
        raise TypeError("summary must be a Summary")
    if not isinstance(target_lo, int) or isinstance(target_lo, bool):
        raise TypeError("target_lo must be an int")
    if not isinstance(target_hi, int) or isinstance(target_hi, bool):
        raise TypeError("target_hi must be an int")
    if target_lo > target_hi:
        raise ValueError("target interval is inverted")
    if domain is not None and not isinstance(domain, IntegerInterval):
        raise TypeError("domain must be an IntegerInterval or None")

    # The output of the summary can never leave [lo, hi].
    a = max(target_lo, summary.lo)
    b = min(target_hi, summary.hi)
    if a > b:
        return EMPTY_INTERVAL

    # Invert the raw affine part for the requested output band, then extend the
    # result over every input that merely saturates onto a band endpoint.
    # The saturated map is monotone, so the preimage of an interval is always
    # one (possibly unbounded) interval.
    if summary.lo == summary.hi:
        # Constant map (a reset or a fully collapsed segment): every integer
        # start lands on the single image value.
        lo, hi = NEG_INF, INF
    elif summary.sign == 1:
        # f(x) = clamp(x + c, lo, hi), non-decreasing.
        lo = NEG_INF if a == summary.lo else a - summary.c
        hi = INF if b == summary.hi else b - summary.c
    else:
        # f(x) = clamp(c - x, lo, hi), non-increasing.
        lo = NEG_INF if b == summary.hi else summary.c - b
        hi = INF if a == summary.lo else summary.c - a

    if domain is not None:
        lo = max(lo, domain.lo)
        hi = min(hi, domain.hi)
        # `lo`/`hi` may be infinity sentinels whose ordering against a finite
        # cut is already correct, but an unbounded tail clipped on its open end
        # keeps the finite cut as its new endpoint.  The interval is empty only
        # when the two surviving finite ordering constraints contradict.
        if not (lo <= hi):
            return EMPTY_INTERVAL
    return IntegerInterval(lo, hi)


# ----------------------------------------------------------------------
# Plain-data serialisation for node-to-node exchange
# ----------------------------------------------------------------------
def encode_summary(summary: Summary) -> dict:
    """Serialise a summary to JSON-friendly plain data (no custom objects)."""

    def endpoint(value: Number):
        if isinstance(value, Infinity):
            return "+inf" if value.positive else "-inf"
        return value

    return {
        "sign": summary.sign,
        "c": summary.c,
        "lo": endpoint(summary.lo),
        "hi": endpoint(summary.hi),
    }


def decode_summary(payload: Mapping[str, Any]) -> Summary:
    """Rebuild a summary from :func:`encode_summary` output."""

    def endpoint(value: Any) -> Number:
        if value == "+inf":
            return INF
        if value == "-inf":
            return NEG_INF
        return value

    return Summary(
        payload["sign"], payload["c"], endpoint(payload["lo"]), endpoint(payload["hi"])
    )
