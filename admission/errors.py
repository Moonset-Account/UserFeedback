"""Exception types for the offline admission library."""

from __future__ import annotations


class AdmissionError(Exception):
    """Base class for library errors (e.g. the prover cannot build a proof)."""


class VerificationFailure(Exception):
    """Raised by strict helpers when a report fails verification.

    Normal batch processing does not raise: failures are collected.  This
    exception is only used by callers that want an exception on failure.
    """

    def __init__(self, stage: str, detail: str) -> None:
        super().__init__(f"[{stage}] {detail}")
        self.stage = stage
        self.detail = detail
