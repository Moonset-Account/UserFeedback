"""Exception types for the reconciliation module."""

from __future__ import annotations


class ReconcileError(Exception):
    """Base class for all reconciliation errors."""


class ConfigError(ReconcileError):
    """Configuration is invalid or incompatible between peers."""


class CodecError(ReconcileError):
    """A wire summary could not be encoded or decoded."""


class CheckpointError(ReconcileError):
    """A checkpoint could not be read, written or restored."""


class RoundIdError(ReconcileError):
    """A round identifier has the wrong shape."""


class UnknownRoundError(ReconcileError):
    """A message references a round for which no checkpoint exists."""

    def __init__(self, round_id: str):
        self.round_id = round_id
        super().__init__(f"no checkpoint retained for round {round_id!r}")


class RoundNotFinalizedError(ReconcileError):
    """The round has not yet passed bucket-level review / detail application."""


class DetailProtocolError(ReconcileError):
    """A detail request/response pair violates the correlation protocol."""


class ProvisionalConflict(ReconcileError):
    """The same id was provisionally recorded with contradictory directions."""
