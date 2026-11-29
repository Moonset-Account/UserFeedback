"""Exact-time geometry for deterministic audio augmentation.

Two stages, deliberately separated:

1. :func:`augment_sample` works entirely in each sample's *own* time base
   (exact rational seconds derived from that sample's native rate) and
   produces :class:`SampleAugmentation`: piecewise speed mapping, the
   retained window, padding offsets, and per-label intervals after
   truncation and stretching.
2. :func:`to_frames` converts those exact times to frame numbers on one
   :class:`AlignmentRule` grid, and derives the padding / loss masks.

:func:`project_sample` is the convenience composition of the two;
:func:`project_batch` runs stage 1 per sample and stage 2 against a shared
grid, which is what "compute per source time base, convert to unified
frames at the end" means operationally.

All times are :class:`fractions.Fraction` seconds.  No floating point is
used in geometry, so a label ending exactly on a frame edge is classified
the same way on every run and on every platform.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any, Hashable, Iterable, Sequence

from .errors import InvalidLabelError, InvalidPlanError, InvalidSampleError

# Random plan parameters are drawn on a one-microsecond tick grid so that the
# generated plan is exact and reproducible from its seed.
_TICK = 1_000_000
_MILLI = 1_000

EDGE_OVERLAP = "overlap"
EDGE_CENTER = "center"
EDGE_POLICIES = (EDGE_OVERLAP, EDGE_CENTER)

REGION_LEAD_PAD = "lead_pad"
REGION_SIGNAL = "signal"
REGION_TAIL_PAD = "tail_pad"


def exact(value: Any) -> Fraction:
    """Convert ``value`` to an exact :class:`Fraction`.

    ``int``, :class:`Fraction`, :class:`Decimal` and numeric strings are
    exact by nature.  Floats are interpreted through their shortest decimal
    representation (``str(value)``) so that ``0.25`` means one quarter, not
    the nearest binary double.  Floats are accepted for convenience; exact
    inputs are preferred at frame boundaries.
    """

    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise TypeError("boolean is not a time/speed value")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("non-finite value")
        return Fraction(value)
    if isinstance(value, str):
        return Fraction(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite value")
        return Fraction(Decimal(str(value)))
    raise TypeError(f"cannot convert {type(value).__name__} to an exact time")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_fraction(value: Any, field: str) -> Fraction:
    try:
        return exact(value)
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise InvalidPlanError(f"{field} is not a valid number: {exc}") from exc


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Sample:
    """A source waveform described in its own native time base.

    Native sample ``i`` occupies ``[i/sr, (i+1)/sr)`` seconds.  The exact
    duration is ``num_native_samples / sample_rate_hz``.
    """

    sample_rate_hz: int
    num_native_samples: int
    name: str = ""

    def __post_init__(self) -> None:
        if not _is_int(self.sample_rate_hz) or self.sample_rate_hz <= 0:
            raise InvalidSampleError("sample_rate_hz must be a positive int")
        if not _is_int(self.num_native_samples) or self.num_native_samples <= 0:
            raise InvalidSampleError("num_native_samples must be a positive int")
        if not isinstance(self.name, str):
            raise InvalidSampleError("name must be a str")

    @property
    def duration_s(self) -> Fraction:
        return Fraction(self.num_native_samples, self.sample_rate_hz)

    def native_frame_time(self, index: int) -> Fraction:
        """Start time of native frame ``index``; ``index`` may equal the count."""
        if not _is_int(index) or index < 0 or index > self.num_native_samples:
            raise InvalidSampleError(
                f"native frame {index!r} outside [0, {self.num_native_samples}]"
            )
        return Fraction(index, self.sample_rate_hz)


@dataclass(frozen=True)
class StretchSegment:
    """A constant-speed region of the *source* timeline.

    A segment of source duration ``d`` and speed ``v > 0`` occupies
    ``d / v`` seconds after augmentation (speed 2.0 halves it).
    """

    src_start_s: Fraction
    src_end_s: Fraction
    speed: Fraction

    def __post_init__(self) -> None:
        start = _require_fraction(self.src_start_s, "src_start_s")
        end = _require_fraction(self.src_end_s, "src_end_s")
        speed = _require_fraction(self.speed, "speed")
        if start < 0:
            raise InvalidPlanError("stretch segment starts before 0")
        if end <= start:
            raise InvalidPlanError("stretch segment must have positive extent")
        if speed <= 0:
            raise InvalidPlanError("stretch speed must be positive")
        object.__setattr__(self, "src_start_s", start)
        object.__setattr__(self, "src_end_s", end)
        object.__setattr__(self, "speed", speed)


@dataclass(frozen=True)
class AugmentPlan:
    """Values that identify one augmentation of one sample.

    ``window_*`` is the retained source window (the random crop); source
    before/after is discarded.  ``lead_pad_s`` / ``tail_pad_s`` are padding
    inserted around the retained signal in the output timeline.
    ``segments`` are sorted, non-overlapping and must lie inside the
    window; source regions not covered by a segment keep speed 1.0.
    """

    seed: int
    window_start_s: Fraction
    window_end_s: Fraction
    lead_pad_s: Fraction = Fraction(0)
    tail_pad_s: Fraction = Fraction(0)
    segments: tuple[StretchSegment, ...] = ()

    def __post_init__(self) -> None:
        if not _is_int(self.seed):
            raise InvalidPlanError("seed must be an int")
        start = _require_fraction(self.window_start_s, "window_start_s")
        end = _require_fraction(self.window_end_s, "window_end_s")
        lead = _require_fraction(self.lead_pad_s, "lead_pad_s")
        tail = _require_fraction(self.tail_pad_s, "tail_pad_s")
        if start < 0:
            raise InvalidPlanError("retained window starts before 0")
        if end <= start:
            raise InvalidPlanError("retained window must have positive extent")
        if lead < 0:
            raise InvalidPlanError("lead_pad_s must be >= 0")
        if tail < 0:
            raise InvalidPlanError("tail_pad_s must be >= 0")
        segments = tuple(self.segments)
        for seg in segments:
            if not isinstance(seg, StretchSegment):
                raise InvalidPlanError("segments must contain StretchSegment values")
        segments = tuple(sorted(segments, key=lambda s: (s.src_start_s, s.src_end_s)))
        previous_end = None
        for seg in segments:
            if seg.src_start_s < start or seg.src_end_s > end:
                raise InvalidPlanError(
                    "stretch segment lies outside the retained window"
                )
            if previous_end is not None and seg.src_start_s < previous_end:
                raise InvalidPlanError("stretch segments overlap")
            previous_end = seg.src_end_s
        object.__setattr__(self, "window_start_s", start)
        object.__setattr__(self, "window_end_s", end)
        object.__setattr__(self, "lead_pad_s", lead)
        object.__setattr__(self, "tail_pad_s", tail)
        object.__setattr__(self, "segments", segments)

    def validate_for(self, sample: Sample) -> None:
        if not isinstance(sample, Sample):
            raise InvalidSampleError("expected a Sample")
        if self.window_end_s > sample.duration_s:
            raise InvalidPlanError(
                f"retained window ends at {self.window_end_s}s after sample "
                f"duration {sample.duration_s}s"
            )

    @property
    def window_duration_s(self) -> Fraction:
        return self.window_end_s - self.window_start_s

    @property
    def total_pad_s(self) -> Fraction:
        return self.lead_pad_s + self.tail_pad_s


@dataclass(frozen=True)
class AlignmentRule:
    """How continuous output time is quantised into frames.

    Frame ``k`` covers ``[origin + k/fr, origin + (k+1)/fr)`` seconds.

    ``edge_policy`` decides which frames a label interval occupies:

    * ``"overlap"`` (default): every frame with positive-duration overlap
      with the label.  Any positive-length label occupies >= 1 frame.
    * ``"center"``: frames whose centre lies inside the label.  A label
      shorter than a frame can occupy zero frames.

    ``num_frames`` may pad the grid beyond what the signal needs; such
    extra frames are reported as padding.
    """

    frame_rate_hz: int
    grid_origin_s: Fraction = Fraction(0)
    num_frames: int | None = None
    edge_policy: str = EDGE_OVERLAP

    def __post_init__(self) -> None:
        if not _is_int(self.frame_rate_hz) or self.frame_rate_hz <= 0:
            raise InvalidPlanError("frame_rate_hz must be a positive int")
        try:
            origin = exact(self.grid_origin_s)
        except (TypeError, ValueError, ArithmeticError) as exc:
            raise InvalidPlanError(f"grid_origin_s is not a valid time: {exc}") from exc
        if origin < 0 or origin >= Fraction(1, self.frame_rate_hz):
            raise InvalidPlanError(
                "grid_origin_s must satisfy 0 <= origin < 1/frame_rate_hz"
            )
        if self.num_frames is not None:
            if not _is_int(self.num_frames) or self.num_frames <= 0:
                raise InvalidPlanError("num_frames must be a positive int or None")
        if self.edge_policy not in EDGE_POLICIES:
            raise InvalidPlanError(
                f"edge_policy must be one of {EDGE_POLICIES}, got {self.edge_policy!r}"
            )
        object.__setattr__(self, "grid_origin_s", origin)

    @property
    def frame_duration_s(self) -> Fraction:
        return Fraction(1, self.frame_rate_hz)


@dataclass(frozen=True)
class Label:
    """A half-open source interval ``[start_s, end_s)`` in seconds."""

    label_id: Hashable
    start_s: Fraction
    end_s: Fraction

    def __post_init__(self) -> None:
        try:
            start = exact(self.start_s)
            end = exact(self.end_s)
        except (TypeError, ValueError, ArithmeticError) as exc:
            raise InvalidLabelError(f"label time is not a valid number: {exc}") from exc
        if start < 0:
            raise InvalidLabelError("label start must be >= 0")
        if end <= start:
            raise InvalidLabelError("label must have positive extent")
        object.__setattr__(self, "start_s", start)
        object.__setattr__(self, "end_s", end)

    @classmethod
    def from_native_frames(
        cls,
        label_id: Hashable,
        sample: Sample,
        first_frame: int,
        last_frame: int,
    ) -> "Label":
        """Build a label from native sample-frame indices ``[first, last)``.

        This is the entry point that keeps each sample on its own time base:
        the interval is ``[first/sr, last/sr)`` for *this* sample's rate.
        """

        if not _is_int(first_frame) or not _is_int(last_frame):
            raise InvalidLabelError("native frame bounds must be ints")
        if first_frame < 0 or last_frame > sample.num_native_samples:
            raise InvalidLabelError("native frame bounds outside the sample")
        if last_frame <= first_frame:
            raise InvalidLabelError("native frame label must have positive extent")
        return cls(
            label_id,
            sample.native_frame_time(first_frame),
            sample.native_frame_time(last_frame),
        )

    @property
    def duration_s(self) -> Fraction:
        return self.end_s - self.start_s


# ---------------------------------------------------------------------------
# Stage 1: source-time-base geometry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SpeedPiece:
    """One affine piece of the source -> augmented-time map.

    ``aug_start_s`` / ``aug_end_s`` are relative to the start of the
    retained window (before lead padding is added).
    """

    src_start_s: Fraction
    src_end_s: Fraction
    aug_start_s: Fraction
    aug_end_s: Fraction
    speed: Fraction

    def map_source(self, t: Fraction) -> Fraction:
        if not (self.src_start_s <= t <= self.src_end_s):
            raise ValueError("source time outside piece")
        return self.aug_start_s + (t - self.src_start_s) / self.speed


@dataclass(frozen=True)
class ProjectedLabel:
    """A label after window truncation and stretching, still in seconds.

    The original source interval is *always* preserved.  When a boundary
    truncates a label, ``clipped_head`` / ``clipped_tail`` are set and the
    retained part is reported separately from the source.  A label wholly
    outside the retained window keeps its source interval and is marked
    ``dropped``.
    """

    label_id: Hashable
    source_start_s: Fraction
    source_end_s: Fraction
    retained_start_s: Fraction | None
    retained_end_s: Fraction | None
    augmented_start_s: Fraction | None
    augmented_end_s: Fraction | None
    clipped_head: bool
    clipped_tail: bool

    @property
    def dropped(self) -> bool:
        return self.retained_start_s is None

    @property
    def narrowed(self) -> bool:
        """True when the retained window cut this label but kept part of it."""
        return not self.dropped and (self.clipped_head or self.clipped_tail)

    @property
    def source_duration_s(self) -> Fraction:
        return self.source_end_s - self.source_start_s

    @property
    def retained_duration_s(self) -> Fraction | None:
        if self.retained_start_s is None:
            return None
        return self.retained_end_s - self.retained_start_s

    @property
    def augmented_duration_s(self) -> Fraction | None:
        if self.augmented_start_s is None:
            return None
        return self.augmented_end_s - self.augmented_start_s


@dataclass(frozen=True)
class SampleAugmentation:
    """Source-time-base result for one sample and one plan."""

    sample: Sample
    plan: AugmentPlan
    pieces: tuple[SpeedPiece, ...]
    signal_start_s: Fraction
    signal_end_s: Fraction
    output_duration_s: Fraction
    labels: tuple[ProjectedLabel, ...]

    @property
    def signal_duration_s(self) -> Fraction:
        return self.signal_end_s - self.signal_start_s

    def source_to_output(self, t: Fraction) -> Fraction:
        """Map a source time inside the retained window to output time."""

        t = exact(t)
        if t < self.plan.window_start_s or t > self.plan.window_end_s:
            raise ValueError("source time outside the retained window")
        if t == self.plan.window_start_s:
            return self.signal_start_s
        if t == self.plan.window_end_s:
            return self.signal_end_s
        return self.signal_start_s + _map_with_pieces(self.pieces, t)


def _build_pieces(plan: AugmentPlan) -> tuple[SpeedPiece, ...]:
    pieces: list[SpeedPiece] = []
    cursor = plan.window_start_s
    augmented = Fraction(0)
    for segment in plan.segments:
        if segment.src_start_s > cursor:
            gap = segment.src_start_s - cursor
            pieces.append(
                SpeedPiece(
                    cursor, segment.src_start_s, augmented, augmented + gap, Fraction(1)
                )
            )
            augmented += gap
            cursor = segment.src_start_s
        stretched = (segment.src_end_s - segment.src_start_s) / segment.speed
        pieces.append(
            SpeedPiece(
                segment.src_start_s,
                segment.src_end_s,
                augmented,
                augmented + stretched,
                segment.speed,
            )
        )
        augmented += stretched
        cursor = segment.src_end_s
    if cursor < plan.window_end_s:
        gap = plan.window_end_s - cursor
        pieces.append(
            SpeedPiece(cursor, plan.window_end_s, augmented, augmented + gap, Fraction(1))
        )
        augmented += gap
    if not pieces:  # pragma: no cover - window extent is validated positive
        raise InvalidPlanError("retained window produced no speed pieces")
    return tuple(pieces)


def _map_with_pieces(pieces: Sequence[SpeedPiece], t: Fraction) -> Fraction:
    # The map is continuous across piece boundaries, so the half-open lookup
    # below is unambiguous for interior times.  The final boundary equals the
    # window end and must be mapped explicitly.
    if t == pieces[-1].src_end_s:
        return pieces[-1].aug_end_s
    for piece in pieces:
        if piece.src_start_s <= t < piece.src_end_s:
            return piece.map_source(t)
    raise ValueError(f"source time {t} not covered by any piece")


def _validate_labels(sample: Sample, labels: Sequence[Label]) -> None:
    seen: set[Hashable] = set()
    for label in labels:
        if not isinstance(label, Label):
            raise InvalidLabelError("labels must be Label values")
        try:
            duplicated = label.label_id in seen
        except TypeError as exc:  # unhashable id
            raise InvalidLabelError(
                f"label id {label.label_id!r} is not hashable"
            ) from exc
        if duplicated:
            raise InvalidLabelError(f"duplicate label id {label.label_id!r}")
        seen.add(label.label_id)
        if label.end_s > sample.duration_s:
            raise InvalidLabelError(
                f"label {label.label_id!r} ends at {label.end_s}s after sample "
                f"duration {sample.duration_s}s"
            )


def augment_sample(
    sample: Sample,
    plan: AugmentPlan,
    labels: Iterable[Label] = (),
) -> SampleAugmentation:
    """Apply window/stretch/padding geometry in the sample's own time base."""

    if not isinstance(sample, Sample):
        raise InvalidSampleError("expected a Sample")
    if not isinstance(plan, AugmentPlan):
        raise InvalidPlanError("expected an AugmentPlan")
    plan.validate_for(sample)
    label_tuple = tuple(labels)
    _validate_labels(sample, label_tuple)

    pieces = _build_pieces(plan)
    augmented_length = pieces[-1].aug_end_s
    signal_start = plan.lead_pad_s
    signal_end = signal_start + augmented_length
    output_duration = signal_end + plan.tail_pad_s

    projected = []
    for label in label_tuple:
        if label.end_s <= plan.window_start_s or label.start_s >= plan.window_end_s:
            projected.append(
                ProjectedLabel(
                    label_id=label.label_id,
                    source_start_s=label.start_s,
                    source_end_s=label.end_s,
                    retained_start_s=None,
                    retained_end_s=None,
                    augmented_start_s=None,
                    augmented_end_s=None,
                    clipped_head=False,
                    clipped_tail=False,
                )
            )
            continue
        retained_start = max(label.start_s, plan.window_start_s)
        retained_end = min(label.end_s, plan.window_end_s)
        augmented_start = signal_start + _map_with_pieces(pieces, retained_start)
        augmented_end = signal_start + _map_with_pieces(pieces, retained_end)
        projected.append(
            ProjectedLabel(
                label_id=label.label_id,
                source_start_s=label.start_s,
                source_end_s=label.end_s,
                retained_start_s=retained_start,
                retained_end_s=retained_end,
                augmented_start_s=augmented_start,
                augmented_end_s=augmented_end,
                clipped_head=label.start_s < plan.window_start_s,
                clipped_tail=label.end_s > plan.window_end_s,
            )
        )

    return SampleAugmentation(
        sample=sample,
        plan=plan,
        pieces=pieces,
        signal_start_s=signal_start,
        signal_end_s=signal_end,
        output_duration_s=output_duration,
        labels=tuple(projected),
    )


# ---------------------------------------------------------------------------
# Stage 2: frame grid, masks, label frames
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FrameLabel:
    """A projected label plus its frame indices on the alignment grid."""

    projected: ProjectedLabel
    frames: tuple[int, ...]
    grid_clipped: bool = False

    @property
    def label_id(self) -> Hashable:
        return self.projected.label_id

    @property
    def source_start_s(self) -> Fraction:
        return self.projected.source_start_s

    @property
    def source_end_s(self) -> Fraction:
        return self.projected.source_end_s

    @property
    def augmented_start_s(self) -> Fraction | None:
        return self.projected.augmented_start_s

    @property
    def augmented_end_s(self) -> Fraction | None:
        return self.projected.augmented_end_s

    @property
    def dropped(self) -> bool:
        return self.projected.dropped

    @property
    def narrowed(self) -> bool:
        return self.projected.narrowed

    @property
    def clipped_head(self) -> bool:
        return self.projected.clipped_head

    @property
    def clipped_tail(self) -> bool:
        return self.projected.clipped_tail

    @property
    def num_frames(self) -> int:
        return len(self.frames)


@dataclass(frozen=True)
class ProjectionResult:
    """Frames, label projections, and masks for one augmented sample."""

    augmentation: SampleAugmentation
    alignment: AlignmentRule
    labels: tuple[FrameLabel, ...]
    padding_mask: tuple[bool, ...]
    loss_mask: tuple[bool, ...]
    partial_mask: tuple[bool, ...]
    regions: tuple[str, ...]

    @property
    def sample(self) -> Sample:
        return self.augmentation.sample

    @property
    def plan(self) -> AugmentPlan:
        return self.augmentation.plan

    @property
    def num_frames(self) -> int:
        return len(self.padding_mask)

    @property
    def padding_frame_count(self) -> int:
        return sum(self.padding_mask)

    @property
    def loss_frame_count(self) -> int:
        return sum(self.loss_mask)

    @property
    def partial_frame_count(self) -> int:
        return sum(self.partial_mask)

    def frame_interval(self, k: int) -> tuple[Fraction, Fraction]:
        if not 0 <= k < self.num_frames:
            raise IndexError(f"frame {k} outside [0, {self.num_frames})")
        origin = self.alignment.grid_origin_s
        start = origin + Fraction(k, self.alignment.frame_rate_hz)
        return start, start + self.alignment.frame_duration_s

    def frames_for(self, label_id: Hashable) -> tuple[int, ...]:
        """Frames occupied by ``label_id``; unknown ids raise ``KeyError``."""

        for fl in self.labels:
            if fl.label_id == label_id:
                return fl.frames
        raise KeyError(label_id)

    def label_mask(self, label_id: Hashable) -> tuple[bool, ...]:
        mask = [False] * self.num_frames
        for k in self.frames_for(label_id):
            mask[k] = True
        return tuple(mask)

    def union_label_mask(self) -> tuple[bool, ...]:
        mask = [False] * self.num_frames
        for fl in self.labels:
            for k in fl.frames:
                mask[k] = True
        return tuple(mask)


def _frame_bounds(
    start_s: Fraction, end_s: Fraction, alignment: AlignmentRule
) -> tuple[int, int]:
    """Inclusive integer frame bounds for label interval [start_s, end_s)."""

    rate = alignment.frame_rate_hz
    origin = alignment.grid_origin_s
    x0 = (start_s - origin) * rate
    x1 = (end_s - origin) * rate
    if alignment.edge_policy == EDGE_OVERLAP:
        return math.floor(x0), math.ceil(x1) - 1
    half = Fraction(1, 2)
    return math.ceil(x0 - half), math.ceil(x1 - half) - 1


def to_frames(augmentation: SampleAugmentation, alignment: AlignmentRule) -> ProjectionResult:
    """Quantise one source-time-base augmentation onto ``alignment``'s grid."""

    if not isinstance(augmentation, SampleAugmentation):
        raise TypeError("expected a SampleAugmentation")
    if not isinstance(alignment, AlignmentRule):
        raise InvalidPlanError("expected an AlignmentRule")

    origin = alignment.grid_origin_s
    duration = augmentation.output_duration_s
    if duration <= origin:
        raise InvalidPlanError(
            "output duration does not reach even one frame past the grid origin"
        )
    required = max(1, math.ceil((duration - origin) * alignment.frame_rate_hz))
    num_frames = alignment.num_frames if alignment.num_frames is not None else required
    if num_frames < required:
        raise InvalidPlanError(
            f"num_frames={num_frames} would truncate the augmented output "
            f"needing {required} frames"
        )

    frame_duration = alignment.frame_duration_s
    signal_start = augmentation.signal_start_s
    signal_end = augmentation.signal_end_s
    padding: list[bool] = []
    loss: list[bool] = []
    partial: list[bool] = []
    regions: list[str] = []
    for k in range(num_frames):
        frame_start = origin + Fraction(k, alignment.frame_rate_hz)
        frame_end = frame_start + frame_duration
        overlap_start = max(frame_start, signal_start)
        overlap_end = min(frame_end, signal_end)
        overlap = overlap_end - overlap_start
        if frame_start < signal_start:
            regions.append(REGION_LEAD_PAD)
        elif frame_start >= signal_end:
            regions.append(REGION_TAIL_PAD)
        else:
            regions.append(REGION_SIGNAL)
        if overlap <= 0:
            padding.append(True)
            loss.append(False)
            partial.append(False)
        elif overlap >= frame_duration:
            padding.append(False)
            loss.append(True)
            partial.append(False)
        else:
            padding.append(False)
            loss.append(False)
            partial.append(True)

    framed: list[FrameLabel] = []
    for projected in augmentation.labels:
        if projected.dropped:
            framed.append(FrameLabel(projected=projected, frames=()))
            continue
        first, last = _frame_bounds(
            projected.augmented_start_s, projected.augmented_end_s, alignment
        )
        grid_clipped = first < 0 or last > num_frames - 1
        clipped_first = max(first, 0)
        clipped_last = min(last, num_frames - 1)
        frames = tuple(range(clipped_first, clipped_last + 1)) if clipped_first <= clipped_last else ()
        framed.append(
            FrameLabel(projected=projected, frames=frames, grid_clipped=grid_clipped)
        )

    return ProjectionResult(
        augmentation=augmentation,
        alignment=alignment,
        labels=tuple(framed),
        padding_mask=tuple(padding),
        loss_mask=tuple(loss),
        partial_mask=tuple(partial),
        regions=tuple(regions),
    )


def project_sample(
    sample: Sample,
    plan: AugmentPlan,
    labels: Iterable[Label] = (),
    alignment: AlignmentRule | None = None,
) -> ProjectionResult:
    """Compose both stages for one sample.

    If ``alignment`` is omitted, the sample's own native rate is used as the
    output grid (frame numbers on the original time base).
    """

    if alignment is None:
        alignment = AlignmentRule(sample.sample_rate_hz)
    augmentation = augment_sample(sample, plan, labels)
    return to_frames(augmentation, alignment)


def project_batch(
    items: Iterable[tuple[Sample, AugmentPlan, Iterable[Label]]],
    alignment: AlignmentRule,
) -> list[ProjectionResult]:
    """Project several samples onto one shared frame grid.

    Each sample is first processed in its own time base; only the final
    ``to_frames`` step uses the common ``alignment``.  Input order is
    preserved.
    """

    if not isinstance(alignment, AlignmentRule):
        raise InvalidPlanError("expected an AlignmentRule")
    results = []
    for sample, plan, labels in items:
        augmentation = augment_sample(sample, plan, labels)
        results.append(to_frames(augmentation, alignment))
    return results


# ---------------------------------------------------------------------------
# Seeded plan generation
# ---------------------------------------------------------------------------


def derive_seed(base_seed: int, index: int) -> int:
    """Derive an independent, reproducible seed for augmentation ``index``.

    A SHA-256 counter over ``(base_seed, index)`` is used rather than
    ``base_seed + index`` (adjacent seeds would correlate) and rather than
    :class:`random.Random`'s string seeding (whose mapping is an interpreter
    implementation detail).  The result is a 63-bit non-negative int.
    """

    base_seed = _require_int(base_seed, "base_seed")
    index = _require_int(index, "index")
    if index < 0:
        raise InvalidPlanError("index must be >= 0")
    digest = hashlib.sha256(
        f"label_projection:seed:{base_seed}:{index}".encode("ascii")
    ).digest()
    return int.from_bytes(digest[:8], "big") >> 1


def _require_int(value: Any, field: str) -> int:
    if not _is_int(value):
        raise InvalidPlanError(f"{field} must be an int")
    return value


class _Uniform:
    """Uniform integer draws from a deterministic SHA-256 counter stream.

    The stream is ``sha256(seed || counter)`` blocks interpreted as
    64-bit big-endian words, and rejection sampling turns them into
    unbiased draws.  Nothing here depends on :mod:`random`, so a seed
    yields the same plan on every supported Python version and platform.
    """

    _BLOCK_BYTES = 8

    def __init__(self, seed: int) -> None:
        self._seed = _require_int(seed, "seed")
        self._counter = 0
        self._buffer = b""
        self._offset = 0

    def _bytes(self, count: int) -> bytes:
        while len(self._buffer) - self._offset < count:
            self._buffer = self._buffer[self._offset:]
            self._offset = 0
            block = hashlib.sha256(
                f"label_projection:draw:{self._seed}:{self._counter}".encode("ascii")
            ).digest()
            self._counter += 1
            self._buffer += block
        chunk = self._buffer[self._offset:self._offset + count]
        self._offset += count
        return chunk

    def word(self) -> int:
        return int.from_bytes(self._bytes(self._BLOCK_BYTES), "big")

    def below(self, bound: int) -> int:
        if bound <= 0:
            raise InvalidPlanError("uniform bound must be positive")
        bits = bound.bit_length()
        # Rejection sampling on ``bits`` low-order bits of a 64-bit word.
        mask = (1 << bits) - 1
        while True:
            candidate = self.word() & mask
            if candidate < bound:
                return candidate

    def range(self, low: int, high: int) -> int:
        """Uniform in ``[low, high]`` inclusive."""
        if high < low:
            raise InvalidPlanError("empty uniform range")
        return low + self.below(high - low + 1)

    def distinct_sorted(self, low: int, high: int, count: int) -> list[int]:
        """``count`` distinct values from ``[low, high)``, ascending."""

        span = high - low
        if count < 0 or count > span:
            raise InvalidPlanError("cannot draw that many distinct values")
        chosen: set[int] = set()
        while len(chosen) < count:
            chosen.add(low + self.below(span))
        return sorted(chosen)


def _draw_us(uniform: _Uniform, bounds: Sequence[Any], field: str) -> int:
    if not isinstance(bounds, (tuple, list)) or len(bounds) != 2:
        raise InvalidPlanError(f"{field} must be a (low, high) pair")
    low = _require_fraction(bounds[0], field)
    high = _require_fraction(bounds[1], field)
    if low < 0 or high < low:
        raise InvalidPlanError(f"invalid {field} range")
    low_us = math.ceil(low * _TICK)
    high_us = math.floor(high * _TICK)
    if high_us < low_us:
        raise InvalidPlanError(f"{field} range is narrower than one microsecond")
    return uniform.range(low_us, high_us)


def make_plan(
    sample: Sample,
    *,
    seed: int,
    crop_duration_s: Any | None = None,
    crop_duration_range_s: tuple[Any, Any] | None = None,
    lead_pad_range_s: tuple[Any, Any] = (0, 0),
    tail_pad_range_s: tuple[Any, Any] = (0, 0),
    num_segments: int = 0,
    speed_range: tuple[Any, Any] = (1, 1),
) -> AugmentPlan:
    """Draw a reproducible augmentation plan for ``sample`` from ``seed``.

    The same ``(sample, seed, parameters)`` always yields an equal plan, and
    therefore equal projections.  Different seeds produce independent
    augmentations (subject to the parameter ranges allowing variation).
    All drawn values sit on a one-microsecond grid and speeds on a
    one-milli-speed grid, so plans are exact and directly comparable.  An
    explicitly supplied ``crop_duration_s`` is floored onto that same tick
    grid (deterministically), so the plan never exceeds the request.
    """

    if not isinstance(sample, Sample):
        raise InvalidSampleError("expected a Sample")
    seed = _require_int(seed, "seed")
    if crop_duration_s is not None and crop_duration_range_s is not None:
        raise InvalidPlanError(
            "pass at most one of crop_duration_s and crop_duration_range_s"
        )
    if not _is_int(num_segments) or num_segments < 0:
        raise InvalidPlanError("num_segments must be a non-negative int")

    duration_us = math.floor(sample.duration_s * _TICK)
    if duration_us <= 0:
        raise InvalidSampleError("sample is shorter than one microsecond")

    uniform = _Uniform(seed)
    if crop_duration_s is not None:
        crop_us = math.floor(_require_fraction(crop_duration_s, "crop_duration_s") * _TICK)
        if crop_us <= 0 or crop_us > duration_us:
            raise InvalidPlanError("crop duration is outside the sample")
    elif crop_duration_range_s is not None:
        if len(crop_duration_range_s) != 2:
            raise InvalidPlanError("crop_duration_range_s must be a pair")
        low_us = max(1, math.ceil(_require_fraction(crop_duration_range_s[0], "crop range") * _TICK))
        high_us = min(
            duration_us,
            math.floor(_require_fraction(crop_duration_range_s[1], "crop range") * _TICK),
        )
        if high_us < low_us:
            raise InvalidPlanError("crop duration range is empty within the sample")
        crop_us = uniform.range(low_us, high_us)
    else:
        crop_us = duration_us

    start_us = uniform.range(0, duration_us - crop_us)
    lead_us = _draw_us(uniform, lead_pad_range_s, "lead_pad_range_s")
    tail_us = _draw_us(uniform, tail_pad_range_s, "tail_pad_range_s")

    segments: list[StretchSegment] = []
    if num_segments > 0:
        if num_segments > crop_us:
            raise InvalidPlanError("more stretch segments than microseconds in window")
        if len(speed_range) != 2:
            raise InvalidPlanError("speed_range must be a pair")
        low_speed = _require_fraction(speed_range[0], "speed_range")
        high_speed = _require_fraction(speed_range[1], "speed_range")
        if low_speed <= 0 or high_speed < low_speed:
            raise InvalidPlanError("invalid speed range")
        low_milli = max(1, math.ceil(low_speed * _MILLI))
        high_milli = math.floor(high_speed * _MILLI)
        if high_milli < low_milli:
            raise InvalidPlanError("speed range is narrower than one milli-speed")
        if num_segments == 1:
            cuts = []
        else:
            cuts = uniform.distinct_sorted(1, crop_us, num_segments - 1)
        bounds = [0, *cuts, crop_us]
        for begin, end in zip(bounds, bounds[1:]):
            speed_milli = uniform.range(low_milli, high_milli)
            segments.append(
                StretchSegment(
                    Fraction(start_us + begin, _TICK),
                    Fraction(start_us + end, _TICK),
                    Fraction(speed_milli, _MILLI),
                )
            )

    return AugmentPlan(
        seed=seed,
        window_start_s=Fraction(start_us, _TICK),
        window_end_s=Fraction(start_us + crop_us, _TICK),
        lead_pad_s=Fraction(lead_us, _TICK),
        tail_pad_s=Fraction(tail_us, _TICK),
        segments=tuple(segments),
    )


def make_plans(
    samples: Sequence[Sample],
    seeds: Sequence[int],
    **plan_kwargs: Any,
) -> tuple[AugmentPlan, ...]:
    """Draw one independent plan per ``(sample, seed)`` pair."""

    if len(samples) != len(seeds):
        raise InvalidPlanError("samples and seeds must have the same length")
    return tuple(
        make_plan(sample, seed=seed, **plan_kwargs)
        for sample, seed in zip(samples, seeds)
    )
