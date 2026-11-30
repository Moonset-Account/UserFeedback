"""Integer-compatible infinity sentinels.

Python's ``float("inf")`` cannot be compared arithmetically with arbitrary
precision integers without precision loss once the integers exceed the float
range.  The problem states integers may be wider than a machine word, so we use
two dedicated sentinel objects that compare against any :class:`int` instead.
"""

from functools import total_ordering


@total_ordering
class Infinity:
    """A signed infinity that orders correctly relative to every :class:`int`.

    Instances are singletons in practice (:data:`balance.INF` and
    :data:`balance.NEG_INF`); only arithmetic that has an unambiguous result on
    the extended integer line is supported.
    """

    __slots__ = ("_positive",)

    def __init__(self, positive: bool):
        self._positive = bool(positive)

    @property
    def positive(self) -> bool:
        return self._positive

    def __repr__(self) -> str:
        return "INF" if self._positive else "NEG_INF"

    def __str__(self) -> str:
        return self.__repr__()

    # -- ordering ---------------------------------------------------------
    def __eq__(self, other):
        if isinstance(other, Infinity):
            return self._positive == other._positive
        return NotImplemented

    def __lt__(self, other):
        if isinstance(other, Infinity):
            # -inf < +inf; equal infinities are handled by __eq__.
            return (not self._positive) and other._positive
        if isinstance(other, int):
            return not self._positive  # -inf < every int, +inf < no int
        return NotImplemented

    def __gt__(self, other):
        if isinstance(other, Infinity):
            return self._positive and not other._positive
        if isinstance(other, int):
            return self._positive  # +inf > every int, -inf > no int
        return NotImplemented

    def __le__(self, other):
        if isinstance(other, Infinity):
            return self == other or self < other
        if isinstance(other, int):
            return not self._positive  # only -inf is <= a finite int
        return NotImplemented

    def __ge__(self, other):
        if isinstance(other, Infinity):
            return self == other or self > other
        if isinstance(other, int):
            return self._positive  # only +inf is >= a finite int
        return NotImplemented

    def __hash__(self) -> int:
        return hash(("Infinity", self._positive))

    def __bool__(self) -> bool:
        return True

    # -- arithmetic -------------------------------------------------------
    def __neg__(self) -> "Infinity":
        return NEG_INF if self._positive else INF

    def __pos__(self) -> "Infinity":
        return self

    def __abs__(self) -> "Infinity":
        return INF

    def __add__(self, other):
        if isinstance(other, Infinity):
            if self._positive != other._positive:
                raise OverflowError("cannot add +inf and -inf")
            return self
        if isinstance(other, int):
            return self
        return NotImplemented

    __radd__ = __add__

    def __sub__(self, other):
        if isinstance(other, Infinity):
            if self._positive == other._positive:
                raise OverflowError("undefined subtraction of equal infinities")
            return self
        if isinstance(other, int):
            return self
        return NotImplemented

    def __rsub__(self, other):
        # other - self
        if isinstance(other, int):
            return -self
        return NotImplemented

    def __mul__(self, other):
        if isinstance(other, int):
            if other == 0:
                raise OverflowError("undefined multiplication 0 * inf")
            return self if other > 0 else -self
        return NotImplemented

    __rmul__ = __mul__


INF = Infinity(True)
NEG_INF = Infinity(False)
