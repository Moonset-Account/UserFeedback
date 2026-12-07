"""Three-way (plus safe) opening judgment against a permitted limit.

The required discrimination is:

* ``EXCEEDS``            — every calibration compatible with the ruler gives a
                           gap strictly larger than the permitted opening
                           ("必然超过许可开口").
* ``POSSIBLE_EXCEED``    — the feasible gap interval straddles the limit:
                           some compatible calibrations stay within the opening
                           and some exceed it ("可能超过").
* ``INCOMPATIBLE``       — the calibration data (intervals + ratio-change
                           cap) admits no piecewise-linear ruler mapping, so
                           no calibrated bounds exist ("无法与标定尺相容").

``WITHIN_LIMIT`` is the fourth, fully compliant outcome: even the longest
feasible gap does not exceed the permitted opening ("必然不超过").
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum

from .calibration import Bounds, RulerCalibration
from .errors import IncompatibleCalibration


class Status(str, Enum):
    """Verdict categories."""

    WITHIN_LIMIT = "within_limit"
    POSSIBLE_EXCEED = "possible_exceed"
    EXCEEDS = "exceeds"
    INCOMPATIBLE = "incompatible"

    @property
    def chinese_label(self) -> str:
        return {
            Status.WITHIN_LIMIT: "必然不超过许可开口",
            Status.POSSIBLE_EXCEED: "可能超过许可开口",
            Status.EXCEEDS: "必然超过许可开口",
            Status.INCOMPATIBLE: "无法与标定尺相容",
        }[self]

    @property
    def required_category(self) -> str:
        """Map onto the three categories requested by the task."""
        return {
            Status.WITHIN_LIMIT: "within",
            Status.POSSIBLE_EXCEED: "possible_exceed",
            Status.EXCEEDS: "exceeds",
            Status.INCOMPATIBLE: "incompatible",
        }[self]


@dataclass
class Judgment:
    """Result of judging one seal-pair opening."""

    status: Status
    permitted_opening: float
    endpoint_1: float
    endpoint_2: float
    distance: Bounds | None = None
    tolerance: float = 1e-12
    calibration_name: str | None = None
    reasons: list[str] = field(default_factory=list)
    diagnostics: dict = field(default_factory=dict)

    @property
    def is_certain_exceed(self) -> bool:
        return self.status is Status.EXCEEDS

    @property
    def is_possible_exceed(self) -> bool:
        return self.status is Status.POSSIBLE_EXCEED

    @property
    def is_incompatible(self) -> bool:
        return self.status is Status.INCOMPATIBLE

    @property
    def is_within_limit(self) -> bool:
        return self.status is Status.WITHIN_LIMIT

    @property
    def minimum_margin(self) -> float | None:
        """``d_min - G``: positive iff even the shortest gap exceeds G."""
        if self.distance is None:
            return None
        return self.distance.lower - self.permitted_opening

    @property
    def maximum_margin(self) -> float | None:
        """``d_max - G``: positive iff some feasible gap exceeds G."""
        if self.distance is None:
            return None
        return self.distance.upper - self.permitted_opening

    def to_dict(self) -> dict:
        return {
            "status": self.status.value,
            "status_zh": self.status.chinese_label,
            "category": self.status.required_category,
            "permitted_opening": self.permitted_opening,
            "endpoint_1": self.endpoint_1,
            "endpoint_2": self.endpoint_2,
            "distance_bounds": self.distance.to_dict() if self.distance else None,
            "minimum_margin": self.minimum_margin,
            "maximum_margin": self.maximum_margin,
            "tolerance": self.tolerance,
            "calibration_name": self.calibration_name,
            "reasons": list(self.reasons),
            "diagnostics": self.diagnostics,
        }


def classify_bounds(
    bounds: Bounds,
    permitted_opening: float,
    *,
    tolerance: float = 1e-12,
) -> Status:
    """Classify inclusive gap bounds against the strict limit ``G``.

    "Exceeds" means strictly ``d > G``; equality is compliant.  ``tolerance``
    is a relative machine-noise scale (multiplied by
    ``max(1, |G|, |lo|, |hi|)``); pass ``0.0`` for exact comparisons.
    """
    g = float(permitted_opening)
    if not math.isfinite(g):
        raise ValueError("permitted_opening must be finite")
    scale = max(1.0, abs(g), abs(bounds.lower), abs(bounds.upper))
    eps = float(tolerance) * scale
    if bounds.lower > g + eps:
        return Status.EXCEEDS
    if bounds.upper > g + eps:
        return Status.POSSIBLE_EXCEED
    return Status.WITHIN_LIMIT


def judge_gap(
    calibration: RulerCalibration,
    endpoint_1: float,
    endpoint_2: float,
    permitted_opening: float,
    *,
    tolerance: float = 1e-12,
) -> Judgment:
    """Compute gap bounds with ``calibration`` and classify vs the opening."""
    a = float(endpoint_1)
    b = float(endpoint_2)
    lo_ep, hi_ep = (a, b) if a <= b else (b, a)
    bounds = calibration.distance_bounds(lo_ep, hi_ep)
    status = classify_bounds(bounds, permitted_opening, tolerance=tolerance)

    reasons: list[str] = []
    g = float(permitted_opening)
    if status is Status.EXCEEDS:
        reasons.append(
            f"shortest feasible gap {bounds.lower:.12g} > permitted opening "
            f"{g:.12g}; every compatible calibration exceeds the limit"
        )
    elif status is Status.POSSIBLE_EXCEED:
        reasons.append(
            f"feasible gap interval [{bounds.lower:.12g}, {bounds.upper:.12g}] "
            f"straddles permitted opening {g:.12g}; exceedance is possible but "
            f"not forced"
        )
    else:
        reasons.append(
            f"longest feasible gap {bounds.upper:.12g} <= permitted opening "
            f"{g:.12g}; every compatible calibration stays within the limit"
        )
    return Judgment(
        status=status,
        permitted_opening=g,
        endpoint_1=lo_ep,
        endpoint_2=hi_ep,
        distance=bounds,
        tolerance=tolerance,
        calibration_name=getattr(calibration, "name", None),
        reasons=reasons,
    )


def evaluate_opening(
    *,
    endpoints: tuple[float, float],
    permitted_opening: float,
    pixels: Sequence[float] | None = None,
    tick_intervals: Sequence[Sequence[float]] | None = None,
    cell_intervals: Sequence[Sequence[float]] | None = None,
    tick_records: Sequence[Sequence[float]] | None = None,
    ratio_change_limit: float | None = None,
    change_mode: str = "absolute",
    tolerance: float = 1e-12,
    name: str = "ruler-calibration",
) -> Judgment:
    """One-shot functional entry point covering all three required outcomes.

    Exactly one of ``tick_intervals`` (with ``pixels``), ``cell_intervals``
    (with ``pixels``), or ``tick_records`` (rows ``[pixel, low, high]``) must
    be supplied.  If the calibration constraints are infeasible the returned
    verdict is :attr:`Status.INCOMPATIBLE` instead of raising
    :class:`IncompatibleCalibration`.  Malformed data and endpoints outside
    the calibrated span still raise the corresponding
    :class:`~seal_ruler.errors.CalibrationError`.
    """
    a, b = endpoints
    try:
        if tick_records is not None:
            cal = RulerCalibration.from_tick_records(
                tick_records,
                ratio_change_limit=ratio_change_limit,
                change_mode=change_mode,
                name=name,
            )
        elif tick_intervals is not None:
            if pixels is None:
                raise ValueError("pixels is required with tick_intervals")
            cal = RulerCalibration.from_tick_intervals(
                pixels,
                tick_intervals,
                ratio_change_limit=ratio_change_limit,
                change_mode=change_mode,
                name=name,
            )
        elif cell_intervals is not None:
            if pixels is None:
                raise ValueError("pixels is required with cell_intervals")
            cal = RulerCalibration.from_cell_lengths(
                pixels,
                cell_intervals,
                ratio_change_limit=ratio_change_limit,
                change_mode=change_mode,
                name=name,
            )
        else:
            raise ValueError(
                "provide one of tick_records, tick_intervals(+pixels), "
                "or cell_intervals(+pixels)"
            )
    except IncompatibleCalibration as exc:
        return Judgment(
            status=Status.INCOMPATIBLE,
            permitted_opening=float(permitted_opening),
            endpoint_1=float(a),
            endpoint_2=float(b),
            distance=None,
            tolerance=tolerance,
            calibration_name=name,
            reasons=[str(exc)],
            diagnostics=getattr(exc, "diagnostics", {}),
        )
    return judge_gap(
        cal, a, b, permitted_opening, tolerance=tolerance
    )
