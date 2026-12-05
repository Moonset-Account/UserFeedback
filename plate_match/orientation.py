"""Fixture orientations: the four allowed rotations of the nameplate."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class Orientation:
    """A counter-clockwise rotation applied to nominal hole coordinates."""

    name: str
    angle_deg: float

    def rotate(self, x: float, y: float) -> Tuple[float, float]:
        """Rotate point ``(x, y)`` counter-clockwise by this orientation."""
        # Exact integer rotation matrices for the four fixture orientations;
        # trig fallback keeps the type general without relying on it elsewhere.
        angle = self.angle_deg % 360.0
        if angle == 0.0:
            return x, y
        if angle == 90.0:
            return -y, x
        if angle == 180.0:
            return -x, -y
        if angle == 270.0:
            return y, -x
        rad = math.radians(angle)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        rx = cos_a * x - sin_a * y
        ry = sin_a * x + cos_a * y
        # Snap trig noise near exact cardinal results to zero.
        if abs(rx) < 1e-15:
            rx = 0.0
        if abs(ry) < 1e-15:
            ry = 0.0
        return rx, ry


# The four orientations the fixture allows, in evaluation order.
ORIENTATION_0 = Orientation("0deg", 0.0)
ORIENTATION_90 = Orientation("90deg", 90.0)
ORIENTATION_180 = Orientation("180deg", 180.0)
ORIENTATION_270 = Orientation("270deg", 270.0)

DEFAULT_ORIENTATIONS: Tuple[Orientation, ...] = (
    ORIENTATION_0,
    ORIENTATION_90,
    ORIENTATION_180,
    ORIENTATION_270,
)
