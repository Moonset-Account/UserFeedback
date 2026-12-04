"""Exception types for the reversible integer-layer runtime."""
from __future__ import annotations


class RevLayerError(Exception):
    """Base class for all runtime errors."""


class SpecError(RevLayerError):
    """A layer specification is invalid (dims, coefficients, divisors)."""


class ShapeError(RevLayerError):
    """An activation pair does not match a layer's declared dimensions."""


class CacheError(RevLayerError):
    """A remainder cache buffer is malformed or out of bounds."""


class TruncatedCacheError(CacheError):
    """A cache blob is shorter than needed for every remainder digit.

    The decoder reports the longest provable prefix via ``recovered``.
    """

    def __init__(
        self,
        message: str,
        *,
        expected: int,
        recovered: int,
        radices: tuple[int, ...],
        available_bits: int,
        required_bits: int,
    ) -> None:
        super().__init__(message)
        self.expected = expected
        self.recovered = recovered
        self.radices = tuple(radices)
        self.available_bits = available_bits
        self.required_bits = required_bits


class SampleError(RevLayerError):
    """Base class for sample-state errors."""


class UnknownSampleError(SampleError):
    """No sample with the given id exists in the batch."""


class SampleExistsError(SampleError):
    """A sample id is already registered."""


class PausedSampleError(SampleError):
    """A paused sample was asked to advance through the forward pipeline."""


class ReorderError(SampleError):
    """A requested batch reorder is not a permutation of the current batch."""
