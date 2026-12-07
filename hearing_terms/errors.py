"""Exceptions raised by the hearing-terms generation library."""

from __future__ import annotations


class HearingTermsError(ValueError):
    """Base class for all validation errors in this library."""


class InvalidGroupError(HearingTermsError):
    """A group's definition is malformed (bad positions, empty words, ...)."""


class InvalidInputError(HearingTermsError):
    """The top-level request is malformed (duplicate groups, bad threshold, ...)."""
