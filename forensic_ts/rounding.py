"""Rounding policies for media timestamps and their exact inverse windows.

All times in this library are integer seconds.  A medium records a displayed
timestamp ``o`` obtained by applying a rounding policy ``R`` with an integer
granularity ``g`` to the (possibly offset-shifted) true local reading ``u``::

    o = R(u)

The forensic solver never guesses about rounding slack: for every observed
value we compute the *complete* integer interval ``W(R, o)`` of true readings
that would produce that observation.  Those intervals are turned into exact
difference constraints by :mod:`forensic_ts.stp`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple


class RoundingMode(str, Enum):
    """How a medium quantises a timestamp to its resolution grid."""

    EXACT = "exact"
    """No quantisation: the displayed value equals the true reading (g ignored)."""

    FLOOR = "floor"
    """Round down toward negative infinity to the nearest grid multiple."""

    CEIL = "ceil"
    """Round up toward positive infinity to the nearest grid multiple."""

    ROUND = "round"
    """Round to nearest grid multiple, ties rounded half up (toward +inf)."""


@dataclass(frozen=True)
class RoundingSpec:
    """A per-field rounding rule of one medium.

    ``granularity`` is the resolution in integer seconds (``g >= 1``).  For
    :data:`RoundingMode.EXACT` the granularity is accepted but ignored.
    """

    mode: RoundingMode = RoundingMode.FLOOR
    granularity: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.mode, RoundingMode):
            try:
                object.__setattr__(self, "mode", RoundingMode(self.mode))
            except ValueError as exc:  # pragma: no cover - defensive
                raise ValueError(f"unknown rounding mode: {self.mode!r}") from exc
        if not isinstance(self.granularity, int) or isinstance(self.granularity, bool):
            raise TypeError("granularity must be an integer number of seconds")
        if self.granularity < 1:
            raise ValueError("granularity must be a positive integer")

    def round_value(self, u: int) -> int:
        """Return the displayed value produced from true integer reading ``u``."""
        if not isinstance(u, int) or isinstance(u, bool):
            raise TypeError("time values must be integer seconds")
        g = self.granularity
        mode = self.mode
        if mode is RoundingMode.EXACT:
            return u
        if mode is RoundingMode.FLOOR:
            return (u // g) * g
        if mode is RoundingMode.CEIL:
            return -((-u) // g) * g
        if mode is RoundingMode.ROUND:
            # Half-up tie handling that is correct for negative u as well.
            return ((u + g // 2) // g) * g
        raise AssertionError(f"unhandled rounding mode {mode!r}")  # pragma: no cover

    def inverse_window(self, observed: int) -> Optional[Tuple[int, int]]:
        """Inclusive integer interval ``[L, U]`` of readings ``u`` with ``R(u)=o``.

        Returns ``None`` when ``observed`` can never be a product of this
        policy (for floor/ceil/round the displayed values must lie on the
        granularity grid).
        """
        if not isinstance(observed, int) or isinstance(observed, bool):
            raise TypeError("observed value must be an integer second")
        mode = self.mode
        if mode is RoundingMode.EXACT:
            return (observed, observed)

        g = self.granularity
        if observed % g != 0:
            return None

        if mode is RoundingMode.FLOOR:
            return (observed, observed + g - 1)
        if mode is RoundingMode.CEIL:
            return (observed - g + 1, observed)
        if mode is RoundingMode.ROUND:
            return (observed - g // 2, observed + (g - 1) // 2)
        raise AssertionError(f"unhandled rounding mode {mode!r}")  # pragma: no cover

    def slack_seconds(self) -> int:
        """Maximum one-sided rounding ambiguity width (window length - 1)."""
        if self.mode is RoundingMode.EXACT:
            return 0
        if self.mode is RoundingMode.ROUND:
            return self.granularity - 1
        return self.granularity - 1

    def describe(self) -> str:
        if self.mode is RoundingMode.EXACT:
            return "exact(1s)"
        return f"{self.mode.value}@{self.granularity}s"


def roundtrip_check(spec: RoundingSpec, true_reading: int, observed: int) -> bool:
    """True iff ``spec.round_value(true_reading) == observed``."""
    return spec.round_value(true_reading) == observed
