"""Public exception types for configuration preflight."""

from __future__ import annotations


class ConfigPreflightError(ValueError):
    """Base class for invalid configuration specifications."""


class SpecError(ConfigPreflightError):
    """The input specification is malformed or violates a hard limit."""


class UnitError(ConfigPreflightError):
    """A unit is unknown or dimensionally incompatible."""
