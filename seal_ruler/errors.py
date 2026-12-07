"""Exceptions for the seal-ruler library."""

from __future__ import annotations


class CalibrationError(ValueError):
    """Base class for calibration / measurement errors."""


class InvalidCalibrationData(CalibrationError):
    """The supplied calibration data is malformed (non-increasing pixels,
    empty intervals, mismatched lengths, ...)."""


class IncompatibleCalibration(CalibrationError):
    """The interval data and the stretch-ratio change cap cannot be
    satisfied simultaneously by any piecewise-linear calibration."""

    def __init__(self, message: str, *, diagnostics: dict | None = None):
        super().__init__(message)
        self.diagnostics = diagnostics or {}


class EndpointOutOfRange(CalibrationError):
    """A query endpoint lies outside the calibrated pixel span.

    The library only interpolates inside the calibrated tick range; it does
    not extrapolate a ruler mapping beyond the last calibrated tick.
    """

    def __init__(self, x: float, span: tuple[float, float]):
        self.x = x
        self.span = span
        super().__init__(
            f"endpoint pixel coordinate {x!r} is outside calibrated span "
            f"[{span[0]!r}, {span[1]!r}]; extrapolation is not supported"
        )
