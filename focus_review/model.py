"""Data model for the original-image order review module.

The module reconstructs which shutter actuations (records) each forensic
photo could have been taken from, given:

* time-ordered signed motor step runs (``StepRecord``),
* a small number of scale-bar focal-plane intervals (``PhotoRecord.scale_interval``),
* the shutter records each photo is allowed to correspond to
  (``PhotoRecord.candidate_shutters``),
* candidate backlash (mechanical gap) widths shared by the whole roll
  (``ReviewInput.gap_candidates``), and
* the inclusive range the lens position at the start of the log may lie in
  (``ReviewInput.start_position_range``).

All lens positions are integer step coordinates in the same unit as the motor
step counts.  A scale-bar reading in physical units is converted to that
coordinate by the caller before constructing :class:`PhotoRecord`.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "ReviewError",
    "StepRecord",
    "ShutterRecord",
    "PhotoRecord",
    "ReviewInput",
    "TrajectoryPoint",
    "ShutterState",
    "LensTrajectory",
    "PhotoAttribution",
    "SolutionSummary",
    "OrderEntry",
    "OrderReview",
    "ReviewResult",
]


class ReviewError(ValueError):
    """Raised when the review input is structurally invalid."""


def _as_tuple(value: Any, *, what: str) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise ReviewError(f"{what} must be a sequence, got {type(value).__name__}")
    return tuple(value)


@dataclass(frozen=True)
class StepRecord:
    """One time-stamped run of motor steps in a single direction.

    Attributes:
        time: Monotonic timestamp of the record.  Step and shutter timestamps
            share one clock domain (any ordered numeric scale works).
        direction: ``+1`` for forward steps, ``-1`` for backward steps.
        steps: Positive integer number of pulses in this run.
        label: Optional human readable label.
        order: Optional tie-break order used when a step record and a shutter
            record share the same ``time``.  Smaller ``order`` sorts first;
            within equal ``(time, order)`` step nodes precede shutter nodes.
    """

    time: float
    direction: int
    steps: int = 1
    label: str | None = None
    order: int = 0

    def __post_init__(self) -> None:
        if self.direction not in (1, -1):
            raise ReviewError(
                f"StepRecord.direction must be +1 or -1, got {self.direction!r}"
            )
        if isinstance(self.steps, bool) or not isinstance(self.steps, int):
            raise ReviewError(f"StepRecord.steps must be an int, got {self.steps!r}")
        if self.steps < 1:
            raise ReviewError(f"StepRecord.steps must be >= 1, got {self.steps}")
        if not isinstance(self.time, (int, float)) or isinstance(self.time, bool):
            raise ReviewError(f"StepRecord.time must be numeric, got {self.time!r}")


@dataclass(frozen=True)
class ShutterRecord:
    """One shutter actuation log entry."""

    shutter_id: str
    time: float
    order: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.shutter_id, str) or not self.shutter_id:
            raise ReviewError("ShutterRecord.shutter_id must be a non-empty string")
        if not isinstance(self.time, (int, float)) or isinstance(self.time, bool):
            raise ReviewError(f"ShutterRecord.time must be numeric, got {self.time!r}")


@dataclass(frozen=True)
class PhotoRecord:
    """One original photo and the evidence attached to it.

    ``candidate_shutters`` is the set of shutter ids the photo may correspond
    to, as established by upstream timing/metadata analysis.  ``scale_interval``
    is the inclusive ``(low, high)`` lens-position interval read from the
    scale bar; ``None`` means the photo has no scale calibration.
    """

    photo_id: str
    candidate_shutters: tuple[str, ...]
    scale_interval: tuple[int, int] | None = None
    note: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.photo_id, str) or not self.photo_id:
            raise ReviewError("PhotoRecord.photo_id must be a non-empty string")
        candidates = _as_tuple(self.candidate_shutters, what=f"photo {self.photo_id} candidates")
        if any(not isinstance(sid, str) or not sid for sid in candidates):
            raise ReviewError(f"photo {self.photo_id}: candidate shutter ids must be non-empty strings")
        object.__setattr__(self, "candidate_shutters", candidates)
        if self.scale_interval is not None:
            interval = self.scale_interval
            if isinstance(interval, Mapping):
                interval = (interval["low"], interval["high"])  # type: ignore[index]
            try:
                lo, hi = interval  # type: ignore[misc]
            except (TypeError, ValueError) as exc:
                raise ReviewError(
                    f"photo {self.photo_id}: scale_interval must be a (low, high) pair"
                ) from exc
            if isinstance(lo, bool) or isinstance(hi, bool) or not (
                isinstance(lo, int) and isinstance(hi, int)
            ):
                raise ReviewError(
                    f"photo {self.photo_id}: scale interval bounds must be integers"
                )
            if lo > hi:
                raise ReviewError(
                    f"photo {self.photo_id}: scale interval low={lo} > high={hi}"
                )
            object.__setattr__(self, "scale_interval", (lo, hi))


@dataclass(frozen=True)
class ReviewInput:
    """Complete input to :func:`focus_review.solver.review`."""

    steps: tuple[StepRecord, ...]
    shutters: tuple[ShutterRecord, ...]
    photos: tuple[PhotoRecord, ...]
    gap_candidates: tuple[int, ...]
    start_position_range: tuple[int, int]
    #: Fixed initial backlash phase in ``[0, width]``.  ``None`` means every
    #: mechanically possible initial phase is part of the legal interpretations.
    initial_gap: int | None = None
    #: Enforce at most one photo per shutter actuation (one click -> one frame).
    unique_shutter_per_photo: bool = True
    #: Require every supplied shutter record to be assigned to some photo.
    cover_all_shutters: bool = False
    #: Require assigned shutter chronology to follow photo input order.
    enforce_input_order: bool = False
    #: Maximum number of witness solutions retained in the result (the full
    #: aggregation always uses every legal interpretation).
    witness_limit: int = 100

    def __post_init__(self) -> None:
        steps = tuple(self.steps)
        shutters = tuple(self.shutters)
        photos = tuple(self.photos)
        gaps = _as_tuple(self.gap_candidates, what="gap_candidates")
        if not gaps:
            raise ReviewError("gap_candidates must contain at least one width")
        norm_gaps: list[int] = []
        for w in gaps:
            if isinstance(w, bool) or not isinstance(w, int):
                raise ReviewError(f"gap width candidate must be an int, got {w!r}")
            if w < 0:
                raise ReviewError(f"gap width candidate must be >= 0, got {w}")
            if w not in norm_gaps:
                norm_gaps.append(w)
        lo, hi = self.start_position_range
        if isinstance(lo, bool) or isinstance(hi, bool) or not (
            isinstance(lo, int) and isinstance(hi, int)
        ):
            raise ReviewError("start_position_range must be an integer (low, high) pair")
        if lo > hi:
            raise ReviewError(f"start_position_range low={lo} > high={hi}")
        if self.initial_gap is not None:
            g = self.initial_gap
            if isinstance(g, bool) or not isinstance(g, int) or g < 0:
                raise ReviewError("initial_gap must be a non-negative int or None")
            if g > max(norm_gaps):
                raise ReviewError(
                    f"initial_gap={g} is outside [0, width] for every candidate "
                    f"width {norm_gaps}"
                )
        if self.witness_limit < 1:
            raise ReviewError("witness_limit must be >= 1")
        object.__setattr__(self, "steps", steps)
        object.__setattr__(self, "shutters", shutters)
        object.__setattr__(self, "photos", photos)
        object.__setattr__(self, "gap_candidates", tuple(norm_gaps))
        object.__setattr__(self, "start_position_range", (lo, hi))

        shutter_ids = [s.shutter_id for s in shutters]
        if len(set(shutter_ids)) != len(shutter_ids):
            raise ReviewError("ShutterRecord.shutter_id values must be unique")
        photo_ids = [p.photo_id for p in photos]
        if len(set(photo_ids)) != len(photo_ids):
            raise ReviewError("PhotoRecord.photo_id values must be unique")
        shutter_set = set(shutter_ids)
        for p in photos:
            unknown = [sid for sid in p.candidate_shutters if sid not in shutter_set]
            if unknown:
                raise ReviewError(
                    f"photo {p.photo_id} references unknown shutter(s): {unknown}"
                )
        if self.cover_all_shutters and len(photos) < len(shutters):
            raise ReviewError(
                "cover_all_shutters=True requires at least as many photos as shutters"
            )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ReviewInput":
        """Build an input from a plain JSON-friendly mapping."""
        steps = [StepRecord(**item) for item in data.get("steps", [])]
        shutters = [ShutterRecord(**item) for item in data.get("shutters", [])]
        photos = [
            PhotoRecord(
                photo_id=item["photo_id"],
                candidate_shutters=tuple(item.get("candidate_shutters", [])),
                scale_interval=(
                    tuple(item["scale_interval"])
                    if item.get("scale_interval") is not None
                    else None
                ),
                note=item.get("note"),
            )
            for item in data.get("photos", [])
        ]
        return cls(
            steps=steps,
            shutters=shutters,
            photos=photos,
            gap_candidates=tuple(data["gap_candidates"]),
            start_position_range=tuple(data["start_position_range"]),
            initial_gap=data.get("initial_gap"),
            unique_shutter_per_photo=bool(data.get("unique_shutter_per_photo", True)),
            cover_all_shutters=bool(data.get("cover_all_shutters", False)),
            enforce_input_order=bool(data.get("enforce_input_order", False)),
            witness_limit=int(data.get("witness_limit", 100)),
        )

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class TrajectoryPoint:
    """One recomputable state snapshot of the backlash integrator."""

    seq: int
    time: float
    event_index: int
    pulse: int
    direction: int
    signed_step: int
    motor_position: int
    lens_position: int
    gap_phase: int
    lens_moved: bool
    phase: str


@dataclass(frozen=True)
class ShutterState:
    """Lens/motor state exactly at a shutter record's timestamp."""

    shutter_id: str
    time: float
    order: int
    motor_position: int
    lens_position: int
    gap_phase: int


@dataclass(frozen=True)
class LensTrajectory:
    """Full deterministic lens trajectory for one concrete interpretation.

    Recompute with :func:`focus_review.backlash.recompute_lens_trajectory` and
    the stored ``width`` / ``start_position`` / ``initial_gap``; the returned
    point sequence must equal ``points`` exactly.
    """

    width: int
    start_position: int
    initial_gap: int
    points: tuple[TrajectoryPoint, ...]
    shutter_states: tuple[ShutterState, ...]

    def shutter_position(self, shutter_id: str) -> int:
        for state in self.shutter_states:
            if state.shutter_id == shutter_id:
                return state.lens_position
        raise KeyError(f"unknown shutter {shutter_id!r}")

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class PhotoAttribution:
    """Aggregated attribution result for one photo."""

    photo_id: str
    candidate_shutters: tuple[str, ...]
    possible_shutters: tuple[str, ...]
    unique: bool
    scale_interval: tuple[int, int] | None
    #: Present only when ``unique`` is True: a canonical legal trajectory.
    trajectory: LensTrajectory | None
    #: candidate shutter id -> short explanation when it was ruled out.
    elimination_reasons: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SolutionSummary:
    """One feasible global interpretation shape.

    A shape fixes the shared width, the initial backlash phase and the
    photo->shutter matching; ``start_low..start_high`` is the inclusive set of
    integer starting lens positions satisfying every scale interval jointly.
    """

    width: int
    initial_gap: int
    assignment: tuple[str, ...]
    start_low: int
    start_high: int

    def assignment_map(self, photo_ids: Sequence[str]) -> dict[str, str]:
        return dict(zip(photo_ids, self.assignment))


@dataclass(frozen=True)
class OrderEntry:
    photo_id: str
    shutter_id: str
    shutter_time: float
    lens_position: int


@dataclass(frozen=True)
class OrderReview:
    canonical_sequence: tuple[OrderEntry, ...]
    input_photo_order: tuple[str, ...]
    input_order_matches_canonical: bool
    input_order_compatible_with_any_legal: bool
    inversions: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ReviewResult:
    feasible: bool
    attributions: tuple[PhotoAttribution, ...]
    possible_map: dict[str, tuple[str, ...]]
    feasible_widths: tuple[int, ...]
    solutions: tuple[SolutionSummary, ...]
    #: Number of feasible (width, initial_gap, matching) shapes.
    solution_shape_count: int
    #: Number of concrete integer start-position interpretations behind them.
    interpretation_count: int
    canonical_trajectory: LensTrajectory | None
    order_review: OrderReview | None
    diagnostics: tuple[str, ...]

    def attribution(self, photo_id: str) -> PhotoAttribution:
        for attr in self.attributions:
            if attr.photo_id == photo_id:
                return attr
        raise KeyError(f"unknown photo {photo_id!r}")

    def possible_shutters(self, photo_id: str) -> tuple[str, ...]:
        return self.possible_map[photo_id]

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)
