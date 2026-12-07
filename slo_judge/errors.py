"""Exceptions raised by the SLO bucket judgement library."""

from __future__ import annotations


class SLOJudgeError(Exception):
    """Base class for all library errors."""


class InvalidInputError(SLOJudgeError):
    """The supplied bucket, window, quantile, or policy is invalid."""


class EmptyPopulationError(InvalidInputError):
    """No deduplicated request domains are available for a quantile."""


class CountMismatchError(InvalidInputError):
    """A window's retained and omitted records do not match its true total."""

    def __init__(self, period: str, accounted: int, total: int) -> None:
        self.period = period
        self.accounted = accounted
        self.total = total
        super().__init__(
            f"Window {period!r}: {accounted} retained/omitted request records "
            f"were supplied but true total_requests is {total}."
        )


class InconsistentConstraintsError(SLOJudgeError):
    """Intersecting a retransmission's bucket constraints leaves no bucket."""

    def __init__(self, request_id: str, constraints: tuple[object, ...]) -> None:
        self.request_id = request_id
        self.constraints = tuple(constraints)
        rendered = ", ".join(repr(c) for c in constraints)
        super().__init__(
            f"Request {request_id!r} has disjoint bucket constraints "
            f"[{rendered}]; their intersection is empty."
        )


class InfeasibleAssignmentError(SLOJudgeError):
    """An internally constructed witness assignment violates its domains."""
