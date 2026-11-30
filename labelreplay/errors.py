"""Errors for the label-replay module."""

from __future__ import annotations


class ReplayError(ValueError):
    """A scenario or commit is structurally invalid.

    Raised for malformed documents, unknown identities, duplicate entries,
    illegal destinations, cycles, and move sources that do not match the
    pre-commit snapshot.
    """


class LabelError(ReplayError):
    """A label is used that is not part of the declared confidentiality order."""
