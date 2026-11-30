"""Offline bidirectional review for security-desktop confirmation lines.

The package implements a defensive, offline-only review of a confirmation
line whose payee, action and note share one visual row.  Callers provide:

* the logical string with per-character source-field provenance;
* isolate spans (nested allowed);
* the already-resolved per-character embedding levels;
* combining-character-cluster (grapheme) boundaries.

It then:

1. Derives visual order by reversing contiguous runs from the highest
   embedding level down to the lowest odd level (UBA rule L2 style).  Each
   isolate is reordered independently and afterwards participates as one
   atomic unit in its parent's ordering.
2. Maps visual drag-selections and screen-reader fragments back to the
   original logical fields and character ranges.
3. Snaps endpoints that cut a combining cluster to the whole cluster.
4. Suspends confirmation text that is visually continuous but spans more than
   one source field, reporting every crossed field boundary.

Nothing here performs network access, character classification or guessing of
direction: levels and clusters are inputs, never inferred.
"""

from __future__ import annotations

from dataclasses import dataclass

from .engine import (
    render_visual,
    reorder,
    resolve_fragment,
    resolve_selection,
)
from .models import (
    FieldBoundary,
    FragmentOccurrence,
    FragmentResult,
    InputError,
    IsolateSpan,
    LogicalInput,
    LogicalRange,
    ReviewStatus,
    SelectionResult,
    VisualCell,
    VisualLine,
)


@dataclass(frozen=True)
class Review:
    """Convenience bundle returned by :func:`review`."""

    line: VisualLine
    selection: SelectionResult | None
    fragment: FragmentResult | None


def review(
    data: LogicalInput,
    visual_start: int | None = None,
    visual_end: int | None = None,
    fragment: str | None = None,
) -> Review:
    """Render the line and optionally resolve a selection and/or fragment."""

    line = render_visual(data)
    selection = None
    fragment_result = None
    if visual_start is not None or visual_end is not None:
        if visual_start is None or visual_end is None:
            raise InputError("visual_start and visual_end must be provided together")
        selection = resolve_selection(data, visual_start, visual_end)
    if fragment is not None:
        fragment_result = resolve_fragment(data, fragment)
    return Review(line=line, selection=selection, fragment=fragment_result)


__all__ = [
    "FieldBoundary",
    "FragmentOccurrence",
    "FragmentResult",
    "InputError",
    "IsolateSpan",
    "LogicalInput",
    "LogicalRange",
    "Review",
    "ReviewStatus",
    "SelectionResult",
    "VisualCell",
    "VisualLine",
    "render_visual",
    "reorder",
    "resolve_fragment",
    "resolve_selection",
    "review",
]
