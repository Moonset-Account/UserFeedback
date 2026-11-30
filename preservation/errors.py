"""Exception hierarchy for the preservation-deadline engine.

Every diagnostic carries a stable machine-readable ``code`` so callers (and
tests) can distinguish *why* a verdict is unobtainable instead of
pattern-matching on message text.
"""

from __future__ import annotations


class PreservationError(Exception):
    """Base class for all library errors."""


class InputError(PreservationError):
    """A caller-supplied value is malformed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


class UnknownTimezoneError(InputError):
    def __init__(self, tz: str) -> None:
        super().__init__("unknown_timezone", f"unknown IANA timezone: {tz!r}")
        self.tz = tz


class NaiveTimestampError(InputError):
    def __init__(self, field: str) -> None:
        super().__init__(
            "naive_timestamp",
            f"{field} must be timezone-aware (UTC or an IANA zone); a naive "
            f"datetime has no defensible instant",
        )
        self.field = field


class DataError(InputError):
    """A code table (calendar, lineage, directive graph) is malformed."""


class LineageError(DataError):
    """The item corpus is not a well-formed lineage forest."""


class EvaluationError(PreservationError):
    """A derivation was impossible or inconsistent."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


class OutOfRangeError(PreservationError):
    """A directive has no effective instant at the requested observation time."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
