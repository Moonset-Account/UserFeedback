"""Error types for the account-recovery drill planning library."""

from __future__ import annotations

from typing import Mapping


class DrillInputError(ValueError):
    """The drill request is malformed (unknown reference, bad cost, ...)."""


class RosterInfeasibleError(RuntimeError):
    """No conflict-free roster can cover every proof position in the nominal state.

    The library still computed the maximum number of fillable positions and a
    corresponding arrangement, which are attached to the exception so callers
    can report the partial plan instead of only seeing a failure.
    """

    def __init__(
        self,
        message: str,
        *,
        max_fillable: int,
        max_arrangement: Mapping[str, str],
        total_positions: int,
    ) -> None:
        super().__init__(message)
        self.max_fillable = max_fillable
        self.max_arrangement = dict(max_arrangement)
        self.total_positions = total_positions
