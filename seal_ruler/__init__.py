"""Length judgment for a bent calibration ruler photographed along a seal edge.

The package implements a interval/calibration model:

* Tick marks have strictly increasing scalar pixel coordinates along the edge
  (arc-length coordinates of the edge polyline, see
  :func:`seal_ruler.geometry.arc_length_coordinates`).
* Each calibration tick carries a true-length interval (calibration
  uncertainty).  The mapping from pixel coordinate to true length is piecewise
  linear between ticks.
* The local stretch ratio of adjacent cells may change by at most a caller
  supplied cap (absolute difference or relative multiplicative change).

The library computes the exact joint shortest/longest possible distance
between two seal endpoints over **all** calibrations compatible with the
intervals and the cap, and classifies the result against a permitted opening.

Only the Python standard library is used.
"""

from .errors import (
    CalibrationError,
    EndpointOutOfRange,
    IncompatibleCalibration,
    InvalidCalibrationData,
)
from .geometry import arc_length_coordinates, order_endpoints
from .calibration import RulerCalibration, Bounds, CalibrationReport, tick_constraint_matrices
from .solver import ChainEnvelope, chain_ratio_envelopes, solve_lp_min, LPResult
from .judge import Status, Judgment, judge_gap, evaluate_opening, classify_bounds

__all__ = [
    "CalibrationError",
    "EndpointOutOfRange",
    "IncompatibleCalibration",
    "InvalidCalibrationData",
    "arc_length_coordinates",
    "order_endpoints",
    "RulerCalibration",
    "Bounds",
    "CalibrationReport",
    "tick_constraint_matrices",
    "ChainEnvelope",
    "chain_ratio_envelopes",
    "solve_lp_min",
    "LPResult",
    "Status",
    "Judgment",
    "judge_gap",
    "evaluate_opening",
    "classify_bounds",
]

__version__ = "1.0.0"
