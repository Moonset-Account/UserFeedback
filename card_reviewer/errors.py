"""Exception types for the card-rule reviewer."""

from __future__ import annotations


class CardReviewerError(ValueError):
    """Base class for all reviewer input / rule errors."""


class RuleValidationError(CardReviewerError):
    """The generation rule itself is malformed (weights, lengths, ...)."""


class RequestValidationError(CardReviewerError):
    """The review request (JSON / API arguments) is malformed."""
