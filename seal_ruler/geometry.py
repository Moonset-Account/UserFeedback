"""Geometry helpers for turning pixel marks on a curved edge into 1-D
coordinates.

The core calibration works with scalar coordinates measured *along the edge*
(pixel arc length).  If the mark positions were read as 2-D image points
along a bent seal edge, :func:`arc_length_coordinates` converts them to
cumulative chord lengths; the bending is then absorbed into these coordinates
and the piecewise-linear calibration.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from .errors import InvalidCalibrationData


def _as_point(p) -> tuple[float, float]:
    if isinstance(p, (str, bytes)):
        raise InvalidCalibrationData(f"not a 2-D point: {p!r}")
    try:
        x, y = p
    except (TypeError, ValueError) as exc:
        raise InvalidCalibrationData(
            f"expected a 2-D point (x, y), got {p!r}"
        ) from exc
    try:
        return float(x), float(y)
    except (TypeError, ValueError) as exc:
        raise InvalidCalibrationData(f"non-numeric point coordinates: {p!r}") from exc


def arc_length_coordinates(points: Sequence) -> list[float]:
    """Return cumulative polyline arc length for ordered 2-D pixel points.

    ``points`` must be ordered along the edge (e.g. tick positions from one
    end of the seal edge to the other).  The first coordinate is ``0.0`` and
    subsequent coordinates are cumulative Euclidean chord lengths.  Duplicate
    consecutive points are allowed (zero-length segment) but the resulting
    calibration still needs strictly increasing *tick* coordinates, which the
    calibration constructor validates.
    """
    if len(points) < 2:
        raise InvalidCalibrationData(
            "arc_length_coordinates needs at least two ordered points"
        )
    coords = [0.0]
    px, py = _as_point(points[0])
    total = 0.0
    for raw in points[1:]:
        x, y = _as_point(raw)
        total += math.hypot(x - px, y - py)
        coords.append(total)
        px, py = x, y
    return coords


def order_endpoints(x1: float, x2: float) -> tuple[float, float]:
    """Return ``(low, high)`` for two scalar pixel coordinates."""
    x1 = float(x1)
    x2 = float(x2)
    if not (math.isfinite(x1) and math.isfinite(x2)):
        raise InvalidCalibrationData("endpoint coordinates must be finite")
    return (x1, x2) if x1 <= x2 else (x2, x1)
