"""Forensic dating support from a fixed vertical pole's shadow in photo sets.

Model
-----
A fixed vertical pole of known height casts a shadow on level ground.  For a
photo taken at a given whole minute:

* The measured shadow length together with the pole height implies the sun
  altitude: ``altitude = atan2(pole_height, shadow_length)``.  A candidate
  minute is only usable when the catalogued sun altitude matches this value
  (within ``altitude_tolerance``) and the sun is above the horizon -- below
  the horizon there is no usable ground shadow.
* The true bearing of the shadow tip (pole base -> shadow tip) is the sun
  azimuth + 180 degrees.  The camera's north calibration of the whole photo
  set may be rotated by one shared, unknown offset ``delta``, so the
  camera-frame measured direction satisfies
  ``measured + delta == azimuth + 180 (mod 360)``.  Each photo therefore
  constrains ``delta`` to a circular arc
  ``center +/- direction_tolerance`` with
  ``center = (azimuth + 180 - measured) mod 360``.

For every candidate date and every whole minute present in the supplied sun
catalogue, the arcs of all photos (placed at ``minute + offset_minutes``) are
intersected on the circle.  The intersection may be empty, one arc, or two
mutually exclusive arcs (possible because arcs wider than a half circle can
overlap on both sides of the circle); every surviving arc is reported
separately.  Arcs that wrap across 0/360 degrees are matched on both sides.

Only the given whole minutes are inspected; no interpolation is performed.

This library is a defensive/forensic dating aid.  It works purely on
caller-supplied synthetic or catalogued data and performs no network, file
or device access.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Mapping, Sequence, Tuple

_EPS = 1e-9
_FULL_CIRCLE = 360.0

__all__ = [
    "SunSample",
    "PhotoObservation",
    "AngleInterval",
    "StartCandidate",
    "intersect_offset_arcs",
    "find_start_candidates",
]


@dataclass(frozen=True)
class SunSample:
    """Sun position for one whole minute of a candidate day.

    Attributes:
        minute: minutes since local midnight, integer in ``[0, 1439]``.
        altitude: sun altitude in degrees above the horizon (<= 0 means the
            sun is below the horizon and no ground shadow is usable).
        azimuth: sun azimuth in degrees, clockwise from true north.
    """

    minute: int
    altitude: float
    azimuth: float


@dataclass(frozen=True)
class PhotoObservation:
    """One photo of the pole, measured in the camera's (rotated) frame.

    Attributes:
        offset_minutes: whole minutes after the first photo of the set
            (the first photo uses 0).
        shadow_direction: measured bearing of the shadow tip in the camera
            frame, in degrees; any real value is accepted and normalised
            modulo 360.
    """

    offset_minutes: int
    shadow_direction: float


@dataclass(frozen=True)
class AngleInterval:
    """Closed bearing interval in degrees on the 0/360 circle.

    ``start <= end`` is an ordinary interval; ``start > end`` means the
    interval wraps across north (0/360 degrees) and both sides must be
    matched.  ``AngleInterval(0.0, 360.0)`` denotes the full circle.
    """

    start: float
    end: float

    @property
    def wraps(self) -> bool:
        """True when the interval crosses the 0/360 degree boundary."""
        return self.start > self.end + _EPS

    def contains(self, angle: float) -> bool:
        """Return True when ``angle`` (degrees) lies inside the interval."""
        a = angle % _FULL_CIRCLE
        if not self.wraps:
            return self.start - _EPS <= a <= self.end + _EPS
        return a >= self.start - _EPS or a <= self.end + _EPS


@dataclass(frozen=True)
class StartCandidate:
    """A still-possible first-photo minute and the shared offset range(s).

    Attributes:
        minute: whole minute (since local midnight) of the first photo.
        offset_intervals: disjoint intervals for the shared camera north
            offset, sorted by ``start``; mutually exclusive intervals are
            kept as separate entries.
    """

    minute: int
    offset_intervals: Tuple[AngleInterval, ...]


def _normalize(angle: float) -> float:
    return angle % _FULL_CIRCLE


def _arc_to_segments(center: float, half_width: float) -> List[Tuple[float, float]]:
    """Represent a circular arc as non-wrapping segments inside [0, 360]."""
    if half_width >= 180.0:
        return [(0.0, _FULL_CIRCLE)]
    lo = (center - half_width) % _FULL_CIRCLE
    hi = (center + half_width) % _FULL_CIRCLE
    if lo <= hi:
        return [(lo, hi)]
    return [(lo, _FULL_CIRCLE), (0.0, hi)]


def _intersect_segment_lists(
    a: Sequence[Tuple[float, float]], b: Sequence[Tuple[float, float]]
) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for lo1, hi1 in a:
        for lo2, hi2 in b:
            lo, hi = max(lo1, lo2), min(hi1, hi2)
            if lo <= hi + _EPS:
                out.append((lo, hi))
    return out


def _segments_to_intervals(
    segments: Sequence[Tuple[float, float]]
) -> Tuple[AngleInterval, ...]:
    """Merge linear segments, rejoining the two sides of the 0/360 cut."""
    if not segments:
        return ()
    ordered = sorted(segments)
    merged: List[List[float]] = [[ordered[0][0], ordered[0][1]]]
    for lo, hi in ordered[1:]:
        if lo <= merged[-1][1] + _EPS:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    intervals: List[AngleInterval] = []
    if (
        len(merged) > 1
        and merged[0][0] <= _EPS
        and merged[-1][1] >= _FULL_CIRCLE - _EPS
    ):
        first = merged.pop(0)
        last = merged.pop()
        intervals.append(AngleInterval(last[0], first[1]))
    intervals.extend(AngleInterval(lo, hi) for lo, hi in merged)
    return tuple(sorted(intervals, key=lambda iv: iv.start))


def intersect_offset_arcs(
    arcs: Sequence[Tuple[float, float]]
) -> Tuple[AngleInterval, ...]:
    """Intersect ``(center, half_width)`` arcs on the bearing circle.

    Returns the surviving disjoint :class:`AngleInterval` entries sorted by
    ``start``; an empty tuple means no shared offset can satisfy all arcs.
    """
    segments: List[Tuple[float, float]] = [(0.0, _FULL_CIRCLE)]
    for center, half_width in arcs:
        if half_width < 0.0:
            raise ValueError("arc half_width must be non-negative")
        segments = _intersect_segment_lists(
            segments, _arc_to_segments(_normalize(center), half_width)
        )
        if not segments:
            break
    return _segments_to_intervals(segments)


def _validate_inputs(
    pole_height: float,
    shadow_length: float,
    direction_tolerance: float,
    altitude_tolerance: float,
    photos: Sequence[PhotoObservation],
) -> None:
    if not math.isfinite(pole_height) or pole_height <= 0.0:
        raise ValueError("pole_height must be a positive finite number")
    if not math.isfinite(shadow_length) or shadow_length <= 0.0:
        raise ValueError("shadow_length must be a positive finite number")
    if not 0.0 <= direction_tolerance <= _FULL_CIRCLE:
        raise ValueError("direction_tolerance must lie in [0, 360] degrees")
    if not 0.0 <= altitude_tolerance <= 180.0:
        raise ValueError("altitude_tolerance must lie in [0, 180] degrees")
    if not photos:
        raise ValueError("at least one photo observation is required")
    offsets = [p.offset_minutes for p in photos]
    if any(not isinstance(o, int) or isinstance(o, bool) or o < 0 for o in offsets):
        raise ValueError("offset_minutes must be non-negative integers")
    if len(set(offsets)) != len(offsets):
        raise ValueError("offset_minutes values must be unique")


def find_start_candidates(
    pole_height: float,
    shadow_length: float,
    direction_tolerance: float,
    sun_by_date: Mapping[date, Sequence[SunSample]],
    photos: Sequence[PhotoObservation],
    altitude_tolerance: float = 0.5,
) -> Dict[date, List[StartCandidate]]:
    """Find, per date, the still-possible first-photo minutes and offsets.

    Args:
        pole_height: measured pole height (any consistent unit).
        shadow_length: measured shadow length (same unit as ``pole_height``).
        direction_tolerance: error tolerance of the shadow-tip direction
            measurement, in degrees (half width of each offset arc).
        sun_by_date: candidate date -> per-minute sun altitude/azimuth
            catalogue.  Only the given whole minutes are checked.
        photos: photo observations with known whole-minute offsets from the
            first photo; all photos share one unknown north offset.
        altitude_tolerance: tolerance for the sun altitude implied by
            ``pole_height``/``shadow_length``, in degrees.

    Returns:
        Mapping of every supplied date to its list of :class:`StartCandidate`
        (possibly empty), ordered by minute.
    """
    _validate_inputs(
        pole_height, shadow_length, direction_tolerance, altitude_tolerance, photos
    )
    implied_altitude = math.degrees(math.atan2(pole_height, shadow_length))
    ordered_photos = sorted(photos, key=lambda p: p.offset_minutes)

    results: Dict[date, List[StartCandidate]] = {}
    for day, samples in sun_by_date.items():
        by_minute: Dict[int, SunSample] = {}
        for sample in samples:
            if (
                not isinstance(sample.minute, int)
                or isinstance(sample.minute, bool)
                or not 0 <= sample.minute < 1440
            ):
                raise ValueError(
                    f"sun sample minute must be an integer in [0, 1439], "
                    f"got {sample.minute!r}"
                )
            if sample.minute in by_minute:
                raise ValueError(
                    f"duplicate sun sample for minute {sample.minute} on {day}"
                )
            by_minute[sample.minute] = sample

        candidates: List[StartCandidate] = []
        for minute in sorted(by_minute):
            arcs: List[Tuple[float, float]] = []
            feasible = True
            for photo in ordered_photos:
                sample = by_minute.get(minute + photo.offset_minutes)
                if sample is None:
                    feasible = False  # minute not given -> not checked
                    break
                if sample.altitude <= 0.0:
                    feasible = False  # sun below horizon: no usable shadow
                    break
                if abs(sample.altitude - implied_altitude) > (
                    altitude_tolerance + _EPS
                ):
                    feasible = False  # shadow length inconsistent
                    break
                center = _normalize(
                    sample.azimuth + 180.0 - _normalize(photo.shadow_direction)
                )
                arcs.append((center, direction_tolerance))
            if not feasible:
                continue
            intervals = intersect_offset_arcs(arcs)
            if intervals:
                candidates.append(
                    StartCandidate(minute=minute, offset_intervals=intervals)
                )
        results[day] = candidates
    return results
