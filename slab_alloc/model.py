"""Core data model: size classes, trace events, segments and schedules."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Tuple

__all__ = [
    "SizeClass",
    "Allocation",
    "Free",
    "Segment",
    "Schedule",
    "alloc",
    "free",
]


@dataclass(frozen=True)
class SizeClass:
    """One slot-size档.

    Attributes
    ----------
    slot_size:
        Slot width in bytes.  Every slot occupies exactly ``slot_size`` bytes
        inside a segment.
    run_pages:
        Number of *consecutive* pages a segment of this class occupies.  A
        segment is therefore one contiguous run of ``run_pages`` pages and is
        exclusively owned by this size class.
    """

    slot_size: int
    run_pages: int

    def __post_init__(self) -> None:
        if self.slot_size <= 0:
            raise ValueError("slot_size must be positive")
        if self.run_pages <= 0:
            raise ValueError("run_pages must be positive")

    @property
    def name(self) -> str:
        return f"s{self.slot_size}"


@dataclass(frozen=True)
class Allocation:
    """An allocation request event.

    ``object_id`` is the trace-level name the later :class:`Free` event refers
    to.  ``size`` and ``alignment`` are byte values; the assigned slot address
    must be a multiple of ``alignment``.
    """

    object_id: str
    size: int
    alignment: int = 1

    def __post_init__(self) -> None:
        if self.size <= 0:
            raise ValueError("allocation size must be positive")
        if self.alignment <= 0 or (self.alignment & (self.alignment - 1)) != 0:
            raise ValueError("alignment must be a positive power of two")


@dataclass(frozen=True)
class Free:
    """Release of a previously allocated object, identified by ``object_id``."""

    object_id: str


def alloc(object_id: str, size: int, alignment: int = 1) -> Allocation:
    """Convenience constructor for :class:`Allocation`."""
    return Allocation(object_id, size, alignment)


def free(object_id: str) -> Free:
    """Convenience constructor for :class:`Free`."""
    return Free(object_id)


@dataclass(frozen=True)
class Segment:
    """A placed contiguous page run serving exactly one size class.

    ``start_page`` is the zero-based page number of the first page and
    ``end_page`` is one past the last page, so the run is the half-open
    interval ``[start_page, end_page)`` of length ``run_pages``.
    """

    seg_id: int
    class_index: int
    start_page: int
    end_page: int
    slot_size: int
    run_pages: int

    @property
    def capacity(self) -> int:
        """Number of whole slots that fit in the segment (page size 4096)."""
        return (self.run_pages * 4096) // self.slot_size

    def slot_address(self, slot_index: int, page_size: int) -> int:
        """Byte address of slot ``slot_index`` inside this segment."""
        return self.start_page * page_size + slot_index * self.slot_size


@dataclass
class Schedule:
    """A concrete, replayable placement plan for one trace.

    Attributes
    ----------
    addresses:
        Byte address assigned to every allocation, keyed by object id.
    segment_by_alloc:
        ``(segment_id, slot_index)`` used by every allocation.
    segments:
        Every segment that was created at some point, keyed by segment id.
    returns:
        ``(event_index, segment_id)`` pairs: after which trace event a fully
        drained segment was given back.
    peak_pages:
        Highest count of requested pages reached (== highest tail page number,
        i.e. one past the highest zero-based page index ever in use).
    peak_page_index:
        Highest zero-based page index ever requested (``peak_pages - 1``);
        -1 when nothing was ever allocated.
    cumulative_slot_waste:
        Sum over all allocation events of ``slot_size - object_size`` bytes.
        This is the cumulative in-slot waste tie-breaker.
    size_waste_time_integral:
        Extra diagnostic: time-integrated wasted slot bytes while objects are
        live.  Not used for ranking; reported for inspection only.
    actions:
        Human-readable per-event action log used by the replay validator.
    """

    addresses: dict = field(default_factory=dict)
    segment_by_alloc: dict = field(default_factory=dict)
    segments: dict = field(default_factory=dict)
    returns: List[Tuple[int, int]] = field(default_factory=list)
    creations: List[Tuple[int, int]] = field(default_factory=list)
    peak_pages: int = 0
    peak_page_index: int = -1
    cumulative_slot_waste: int = 0
    size_waste_time_integral: int = 0
    actions: List[str] = field(default_factory=list)
