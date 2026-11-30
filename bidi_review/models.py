"""Data model for the offline bidirectional review module.

The module never performs network access and never guesses the direction of a
character: callers supply the resolved per-character embedding levels and the
combining-character-cluster boundaries explicitly.  Isolates are described as
half-open index spans into the logical character arrays.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ReviewStatus(str, Enum):
    """Outcome of mapping a visual selection / screen-reader fragment."""

    OK = "ok"
    """The touched visual text belongs to exactly one logical field."""

    SUSPENDED_CROSS_FIELD = "suspended_cross_field"
    """The selection is visually continuous but crosses a field boundary.

    The confirmation text must be held back; ``field_boundaries`` describes
    where the logical sources change.
    """

    OUT_OF_RANGE = "out_of_range"
    """No logical content is covered (for example an empty zero-width pick)."""


class InputError(ValueError):
    """Raised when the supplied logical input is internally inconsistent."""


@dataclass(frozen=True)
class IsolateSpan:
    """A half-open logical span ``[start, end)`` that forms one isolate.

    Isolates may nest.  An isolate is reordered independently and then takes
    part in the ordering of its parent as a single atomic unit.

    ``outer_level`` is the resolved embedding level assigned to the isolate
    unit in the parent run.  When ``None`` it is derived from the level of the
    first character of the span (all characters of a cluster share a level and
    cluster boundaries cannot cut an isolate).
    """

    start: int
    end: int
    outer_level: int | None = None


@dataclass(frozen=True)
class LogicalInput:
    """Logical document with explicit provenance and direction metadata.

    All arrays are indexed by *character* (code-point) offset.

    text
        The logical string in reading (logical) order.
    fields
        Source-field identifier for every character.
    levels
        Resolved bidirectional embedding level for every character.
    cluster_starts
        Sorted start offsets of combining-character clusters (grapheme
        clusters).  Every character belongs to exactly one cluster and the
        list must start at ``0`` and be strictly increasing.
    isolates
        Optional isolate spans, possibly nested but never partially
        overlapping.
    """

    text: str
    fields: tuple[str, ...]
    levels: tuple[int, ...]
    cluster_starts: tuple[int, ...]
    isolates: tuple[IsolateSpan, ...] = ()


@dataclass(frozen=True)
class LogicalRange:
    """One mapped fragment inside a single logical source field."""

    field: str
    start: int
    end: int
    cluster_start: int
    cluster_end: int


@dataclass(frozen=True)
class FieldBoundary:
    """A visual position at which the logical source field changes."""

    visual_offset: int
    left_field: str
    right_field: str


@dataclass(frozen=True)
class VisualCell:
    """One code-point position after reordering."""

    char: str
    logical_index: int
    level: int
    field: str
    cluster_id: int
    isolate_id: int


@dataclass(frozen=True)
class VisualLine:
    """Result of rendering a :class:`LogicalInput` to visual order."""

    visual_text: str
    cells: tuple[VisualCell, ...]
    cluster_ids: tuple[int, ...]
    field_boundaries: tuple[FieldBoundary, ...]


@dataclass(frozen=True)
class SelectionResult:
    """Result of :func:`bidi_review.resolve_selection`."""

    status: ReviewStatus
    logical_ranges: tuple[LogicalRange, ...] = ()
    visual_start: int = 0
    visual_end: int = 0
    snapped: bool = False
    field_boundaries: tuple[FieldBoundary, ...] = ()


@dataclass(frozen=True)
class FragmentOccurrence:
    """One visual occurrence of a screen-reader fragment."""

    visual_start: int
    visual_end: int
    result: SelectionResult


@dataclass(frozen=True)
class FragmentResult:
    """Result of :func:`bidi_review.resolve_fragment`.

    A fragment may occur more than once when the same characters come from
    different source fields; every occurrence is reported separately instead
    of guessing which one the user meant.
    """

    fragment: str
    occurrences: tuple[FragmentOccurrence, ...] = ()
    status: ReviewStatus = ReviewStatus.OUT_OF_RANGE
    snapped: bool = False


@dataclass
class _Cluster:
    """Mutable internal record for one combining-character cluster."""

    start: int
    end: int
    field: str
    level: int
    isolate_id: int
    chars: str


@dataclass
class _Isolate:
    """Mutable internal record for one isolate (tree node)."""

    span_id: int
    start: int
    end: int
    outer_level: int
    parent_id: int
    child_ids: list[int] = field(default_factory=list)
    cluster_ids: list[int] = field(default_factory=list)
    # Cluster/unit ids in visual order, filled during reordering.
    visual_unit_ids: list[int] = field(default_factory=list)
