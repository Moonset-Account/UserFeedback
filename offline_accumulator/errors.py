"""Exception hierarchy for the offline accumulator library."""

from __future__ import annotations


class AccumulatorError(Exception):
    """Base class for every error raised by this library."""


class ReceiptFormatError(AccumulatorError):
    """A receipt is malformed or violates the version / representative rules."""


class SignatureError(AccumulatorError):
    """The synthetic registration-authority signature did not verify."""


class ReceiptEquationError(AccumulatorError):
    """A mandated accumulator power equation failed to hold."""


class ReceiptConflictError(AccumulatorError):
    """Two distinct receipts claim the same predecessor version (a fork).

    The library never picks one branch and splices fields from the other.
    The conflicting receipt is recorded on the ledger's ``conflicts`` list.
    """

    def __init__(self, message: str, *, conflict: object | None = None) -> None:
        super().__init__(message)
        self.conflict = conflict


class StaleCredentialError(AccumulatorError):
    """A receipt is older than the credential version it is offered to."""


class CredentialRevokedError(AccumulatorError):
    """An operation requires an active credential but the member is revoked."""


class RegistryError(AccumulatorError):
    """Representative assignment violates prime / uniqueness rules."""
