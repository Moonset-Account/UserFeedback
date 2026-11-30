"""Exceptions raised by :mod:`threshold_acceptance`."""


class ThresholdError(ValueError):
    """Malformed thresholds, trials, sites, caps, bias bounds or witnesses."""


class ThresholdSolveError(ThresholdError):
    """No candidate threshold pair satisfies every site's false-accept cap."""
