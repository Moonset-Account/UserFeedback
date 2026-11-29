"""Validation errors raised by the offline thumbnail auditor."""

from __future__ import annotations


class AuditValidationError(ValueError):
    """Raised when a synthetic scenario is internally inconsistent."""


class ScenarioFormatError(AuditValidationError):
    """Raised when a JSON scenario cannot be parsed into the public model."""
