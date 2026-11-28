"""Exceptions raised by :mod:`logindex`."""

from __future__ import annotations


class IndexFormatError(ValueError):
    """A serialized index is malformed or internally inconsistent."""


class PatternError(ValueError):
    """A query pattern is empty or otherwise unusable."""


__all__ = ["IndexFormatError", "PatternError"]
