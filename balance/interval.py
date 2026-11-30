"""Inclusive integer intervals used by the reverse-lookup API."""

from .infinity import INF, NEG_INF, Infinity


class IntegerInterval:
    """A closed integer interval ``[lo, hi]``.

    Endpoints are plain :class:`int` values or the infinity sentinels, so
    unbounded tails (whole runs of legal starts that saturate onto an endpoint)
    can be represented exactly.  The empty interval is exposed separately as
    :data:`EMPTY_INTERVAL`; constructing one directly raises ``ValueError``.
    """

    __slots__ = ("lo", "hi")

    def __init__(self, lo, hi):
        if not isinstance(lo, (int, Infinity)) or isinstance(lo, bool):
            raise TypeError("interval endpoints must be int or Infinity")
        if not isinstance(hi, (int, Infinity)) or isinstance(hi, bool):
            raise TypeError("interval endpoints must be int or Infinity")
        if lo > hi:
            raise ValueError(f"empty interval [{lo}, {hi}] is not representable")
        self.lo = lo
        self.hi = hi

    # ------------------------------------------------------------------
    @property
    def bounded(self) -> bool:
        """True when both endpoints are finite integers."""

        return isinstance(self.lo, int) and isinstance(self.hi, int)

    @property
    def is_tail(self) -> bool:
        """True when at least one end stretches to infinity."""

        return not self.bounded

    def __iter__(self):
        """Iterate the contained integers.

        Unbounded intervals raise instead of pretending to be finite.
        """

        if not self.bounded:
            raise OverflowError(f"cannot enumerate unbounded interval {self!r}")
        value = self.lo
        while value <= self.hi:
            yield value
            value += 1

    def __len__(self):
        if not self.bounded:
            raise OverflowError(f"unbounded interval {self!r} has no finite length")
        return self.hi - self.lo + 1

    def __contains__(self, value) -> bool:
        return self.lo <= value <= self.hi

    def __eq__(self, other):
        if not isinstance(other, IntegerInterval):
            return NotImplemented
        return self.lo == other.lo and self.hi == other.hi

    def __hash__(self) -> int:
        return hash((IntegerInterval, self.lo, self.hi))

    def __repr__(self) -> str:
        return f"IntegerInterval({self.lo!r}, {self.hi!r})"

    def __str__(self) -> str:
        return f"[{self.lo}, {self.hi}]"


class _EmptyInterval:
    """Sentinel for the empty preimage (the target output range is unreachable)."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    lo = INF  # vacuously: no value lies inside
    hi = NEG_INF
    bounded = True
    is_tail = False

    def __contains__(self, value) -> bool:
        return False

    def __iter__(self):
        return iter(())

    def __len__(self) -> int:
        return 0

    def __bool__(self) -> bool:
        return False

    def __eq__(self, other):
        return isinstance(other, _EmptyInterval)

    def __hash__(self) -> int:
        return hash("EMPTY_INTERVAL")

    def __repr__(self) -> str:
        return "EMPTY_INTERVAL"


EMPTY_INTERVAL = _EmptyInterval()
