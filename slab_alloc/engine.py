"""Exhaustive slab-placement planner and free-space inventory.

Rules implemented (see README for the full specification)
---------------------------------------------------------
* A segment is one contiguous run of ``run_pages`` pages owned by exactly one
  size class; pages of one segment never serve another class.
* Slot ``k`` of a segment starting at page ``p`` has byte address
  ``p*page_size + k*slot_size`` and is usable only when that address is a
  multiple of the requested object alignment.
* Freed slots become reusable immediately.  Object addresses never move while
  the object is live.
* A segment is returned to the system only once every object in it has been
  freed.  Returning merges the run into a contiguous free hole that any size
  class may reclaim later; a fully free tail run shrinks the high-water tail.
* The peak is the highest tail page number reached (one past the highest page
  index ever requested).

The planner enumerates every legal choice (which eligible class, the free
slot of which existing segment, which hole or tail position for a new
segment) and returns the plan with the smallest peak, breaking ties by the
smallest cumulative in-slot waste.  With at most twelve allocations per trace
the branching is small; geometry-based state canonicalisation, slot symmetry
cuts and dominance pruning keep the memoised suffix DP tight, and an
independent brute-force planner in the tests checks its optimality.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .model import Allocation, Free, Schedule, Segment, SizeClass

__all__ = [
    "simulate",
    "replay_and_verify",
    "inspect_free_space",
    "FreeSpaceInventory",
    "InventorySnapshot",
    "InfeasibleTrace",
    "validate_trace",
    "MAX_ALLOCS_PER_TRACE",
]

MAX_ALLOCS_PER_TRACE = 12


class InfeasibleTrace(Exception):
    """Raised when no size class in the table can serve some allocation."""


# ---------------------------------------------------------------------------
# Trace validation
# ---------------------------------------------------------------------------

def validate_trace(trace: Sequence) -> None:
    """Check static trace rules: event types, ids and the 12-allocation cap."""
    live: Dict[str, Allocation] = {}
    n_alloc = 0
    for event in trace:
        if isinstance(event, Allocation):
            if event.object_id in live:
                raise ValueError(
                    f"object {event.object_id!r} allocated twice without a free"
                )
            live[event.object_id] = event
            n_alloc += 1
            if n_alloc > MAX_ALLOCS_PER_TRACE:
                raise ValueError(
                    f"trace has more than {MAX_ALLOCS_PER_TRACE} allocations"
                )
        elif isinstance(event, Free):
            if event.object_id not in live:
                raise ValueError(
                    f"free of non-live object {event.object_id!r}"
                )
            del live[event.object_id]
        else:
            raise TypeError(f"unsupported trace event: {event!r}")


# ---------------------------------------------------------------------------
# Free-space inventory
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InventorySnapshot:
    """Free-space state at one instant.

    ``holes`` are maximal free page intervals ``[start, end)`` below
    ``tail_page``.  ``total_free_pages`` counts every unowned page, but a
    segment can only be placed inside *one* hole, hence ``can_fit`` inspects
    individual hole lengths -- two moments with identical total free pages can
    disagree on whether the next segment fits.
    """

    tail_page: int
    holes: Tuple[Tuple[int, int], ...]
    total_free_pages: int

    def can_fit(self, run_pages: int) -> bool:
        return any(end - start >= run_pages for start, end in self.holes)

    def largest_hole(self) -> int:
        return max((end - start for start, end in self.holes), default=0)


@dataclass
class FreeSpaceInventory:
    """Incremental bookkeeping of owned segments and free holes.

    Usable on hand-built segment sets so tests can construct arbitrary
    fragmentation moments.  ``tail_page`` is the arena's high-water end and is
    maintained explicitly: removing segments never lowers it (the arena does
    not shrink on paper), while :meth:`snapshot` reports the free holes below
    it including the trailing free region.
    """

    page_size: int = 4096
    segments: Dict[int, Segment] = field(default_factory=dict)
    tail_page: int = 0

    def add_segment(self, segment: Segment) -> None:
        if segment.seg_id in self.segments:
            raise ValueError(f"duplicate segment id {segment.seg_id}")
        for other in self.segments.values():
            if not (segment.end_page <= other.start_page
                    or other.end_page <= segment.start_page):
                raise ValueError("segment overlaps an existing segment")
        self.segments[segment.seg_id] = segment
        if segment.end_page > self.tail_page:
            self.tail_page = segment.end_page

    def remove_segment(self, seg_id: int) -> None:
        del self.segments[seg_id]

    def snapshot(self) -> InventorySnapshot:
        return inspect_free_space(tuple(self.segments.values()), self.tail_page)


def inspect_free_space(
    segments: Sequence[Segment], tail_page: Optional[int] = None
) -> InventorySnapshot:
    """Compute maximal free holes below the tail for an arbitrary segment set."""
    ordered = sorted(segments, key=lambda s: (s.start_page, s.end_page))
    if tail_page is None:
        tail_page = max((s.end_page for s in ordered), default=0)
    holes: List[Tuple[int, int]] = []
    cursor = 0
    owned = 0
    for seg in ordered:
        if seg.start_page > cursor:
            holes.append((cursor, seg.start_page))
        owned += seg.end_page - seg.start_page
        cursor = max(cursor, seg.end_page)
    if cursor < tail_page:
        holes.append((cursor, tail_page))
    return InventorySnapshot(
        tail_page=tail_page,
        holes=tuple(holes),
        total_free_pages=tail_page - owned,
    )


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def _slot_capacity(seg: Segment, page_size: int) -> int:
    return (seg.run_pages * page_size) // seg.slot_size


def _slot_aligned(seg: Segment, slot_index: int, alignment: int,
                  page_size: int) -> bool:
    address = seg.start_page * page_size + slot_index * seg.slot_size
    return address % alignment == 0


def _holes(segments: Tuple[Segment, ...], tail: int) -> List[Tuple[int, int]]:
    ordered = sorted(segments, key=lambda s: s.start_page)
    out: List[Tuple[int, int]] = []
    cursor = 0
    for seg in ordered:
        if seg.start_page > cursor:
            out.append((cursor, seg.start_page))
        cursor = seg.end_page
    if cursor < tail:
        out.append((cursor, tail))
    return out


def _segments_of_class(segments: Tuple[Segment, ...], ci: int):
    return [s for s in segments if s.class_index == ci]


def _still_occupied(seg: Segment, live: Dict[str, Tuple[int, int]]) -> bool:
    return any(sid == seg.seg_id for sid, _ in live.values())


def _alloc_sizes(trace: Sequence) -> Dict[str, int]:
    return {e.object_id: e.size for e in trace if isinstance(e, Allocation)}


def _canonical(segments: Tuple[Segment, ...],
               live: Dict[str, Tuple[int, int]]):
    """Normalise segment ids by geometry.

    Segments are re-numbered by ascending start page, so the same physical
    layout reached through different creation orders collapses into one memo
    state.  Live-object references are rewritten to the new ids.  New objects
    are returned (the caller's mutable ``live`` dict is never mutated here).
    """
    ordered = sorted(segments, key=lambda s: (s.start_page, s.end_page,
                                              s.class_index))
    id_map = {old.seg_id: new_id for new_id, old in enumerate(ordered)}
    new_segments = tuple(
        Segment(id_map[s.seg_id], s.class_index, s.start_page, s.end_page,
                s.slot_size, s.run_pages)
        for s in ordered
    )
    new_live = {obj: (id_map[sid], slot)
                for obj, (sid, slot) in live.items()}
    return new_segments, new_live


def _live_key(live: Dict[str, Tuple[int, int]]) -> Tuple:
    return tuple(sorted((obj, sid, slot) for obj, (sid, slot) in live.items()))


def _new_segment_starts(segments: Tuple[Segment, ...], tail: int,
                        run_pages: int) -> List[int]:
    """Candidate start pages: every hole start that fits, plus the tail."""
    starts = [s for s, e in _holes(segments, tail) if e - s >= run_pages]
    starts.append(tail)
    seen: set = set()
    ordered: List[int] = []
    for s in starts:
        if s not in seen:
            seen.add(s)
            ordered.append(s)
    return ordered


def _aligned_free_slots(seg: Segment, alignment: int, page_size: int,
                        slot_bound: int, occupied: set) -> List[int]:
    """Free, aligned slot indices worth enumerating.

    Two free aligned slots are interchangeable for the current allocation
    (their addresses differ but both satisfy every constraint, and future
    events address objects rather than slots), so only the lowest-index free
    aligned slot of the segment is ever needed.  The helper keeps that one
    slot while still honouring the ``slot_bound`` safety ceiling.
    """
    cap = _slot_capacity(seg, page_size)
    for k in range(min(cap, slot_bound * max(1, alignment))):
        if k not in occupied and _slot_aligned(seg, k, alignment, page_size):
            return [k]
    return []


# ---------------------------------------------------------------------------
# Exhaustive planner (suffix dynamic programming)
# ---------------------------------------------------------------------------

def simulate(
    trace: Sequence,
    classes: Sequence[SizeClass],
    page_size: int = 4096,
) -> Schedule:
    """Find the best schedule for one trace under one fixed size table.

    Returns the :class:`Schedule` with minimum peak page count; ties are
    resolved by minimum cumulative in-slot waste.  Raises
    :class:`InfeasibleTrace` when an allocation fits no class.

    The search is a suffix DP.  A memo state contains only structural
    quantities (event index, segment geometry, which object occupies which
    slot, current tail); cumulative peak/waste of the prefix are *edge
    contributions* added on top of the optimal suffix value, so identical
    structural states reached via different prefixes share one sub-problem.
    """
    validate_trace(trace)
    classes = tuple(classes)
    if not trace:
        return Schedule()
    if not classes:
        raise InfeasibleTrace("empty size table cannot serve allocations")
    if len(set(c.slot_size for c in classes)) != len(classes):
        raise ValueError("size classes must have distinct slot sizes")
    if page_size <= 0 or (page_size & (page_size - 1)) != 0:
        raise ValueError("page_size must be a positive power of two")

    n_allocs = sum(isinstance(e, Allocation) for e in trace)
    sizes = _alloc_sizes(trace)
    memo: Dict[tuple, tuple] = {}

    def dfs(t, segments, live, tail):
        """Return the lexicographically minimal suffix tuple.

        Tuple layout: ``(future_peak, future_waste, log)`` where
        ``future_peak`` is the absolute tail-page high-water mark reachable in
        the suffix (the tail can both grow and shrink there) and future waste
        counts only allocations still to come.  The diagnostic time-integral
        is not part of the optimisation; it is recomputed from the winning
        action log in :func:`_build_schedule`.
        """
        if t == len(trace):
            return (0, 0, ())
        # Canonicalise by geometry so creation order never splits states.
        segments, live = _canonical(segments, live)
        key = (t, segments, _live_key(live), tail)
        cached = memo.get(key)
        if cached is not None:
            return cached

        event = trace[t]
        if isinstance(event, Free):
            return _free_transition(t, event, segments, live, tail, dfs,
                                    classes, sizes)

        if event.alignment > page_size:
            raise InfeasibleTrace(
                f"alignment {event.alignment} exceeds page size"
            )
        best = None
        eligible = [(ci, sc) for ci, sc in enumerate(classes)
                    if sc.slot_size >= event.size]
        # Which eligible classes currently offer a usable free aligned slot?
        offering: Dict[int, list] = {}
        for ci, sc in eligible:
            options = []
            for seg in _segments_of_class(segments, ci):
                occupied = {k for (sid, k) in live.values()
                            if sid == seg.seg_id}
                options.extend(
                    (seg, slot)
                    for slot in _aligned_free_slots(
                        seg, event.alignment, page_size, n_allocs, occupied
                    )
                )
            if options:
                offering[ci] = options

        if offering:
            # Dominance rule: an existing free slot costs no new pages.  Among
            # offering classes only the smallest slot size can be optimal
            # (larger slots strictly add waste at the same page cost).  A new
            # segment is worth considering only for a *smaller* class that has
            # no free slot: it may match the peak while wasting less.
            min_offered = min(classes[ci].slot_size for ci in offering)
            for ci, options in offering.items():
                if classes[ci].slot_size != min_offered:
                    continue
                for seg, slot in options:
                    candidate = _alloc_in_slot(
                        t, event, seg, slot, classes[ci], segments, live,
                        tail, dfs, page_size,
                    )
                    best = _min_tuple(best, candidate)
            for ci, sc in eligible:
                if ci in offering or sc.slot_size >= min_offered:
                    continue
                for start in _new_segment_starts(segments, tail,
                                                  sc.run_pages):
                    candidate = _alloc_new_segment(
                        t, event, ci, sc, start, segments, live, tail, dfs,
                        page_size,
                    )
                    best = _min_tuple(best, candidate)
        else:
            # No existing slot can serve the request: every eligible class
            # may open a new segment.
            for ci, sc in eligible:
                for start in _new_segment_starts(segments, tail,
                                                  sc.run_pages):
                    candidate = _alloc_new_segment(
                        t, event, ci, sc, start, segments, live, tail, dfs,
                        page_size,
                    )
                    best = _min_tuple(best, candidate)

        if best is None:
            raise InfeasibleTrace(
                f"no class can serve allocation {event.object_id!r} "
                f"(size={event.size}, align={event.alignment})"
            )
        memo[key] = best
        return best

    suffix_peak, waste, log = dfs(0, (), {}, 0)
    # With an empty initial arena the absolute suffix peak is exactly the
    # overall high-water mark of the winning schedule.
    return _build_schedule(trace, classes, page_size, suffix_peak, waste,
                           list(log))


def _min_tuple(best, candidate):
    if candidate is None:
        return best
    if best is None or (candidate[0], candidate[1]) < (best[0], best[1]):
        return candidate
    return best


def _alloc_in_slot(t, event, seg, slot, sc, segments, live, tail, dfs,
                   page_size):
    address = seg.slot_address(slot, page_size)
    live[event.object_id] = (seg.seg_id, slot)
    added = sc.slot_size - event.size
    # The segment id is logged as a placeholder: memo states canonicalise ids
    # by geometry, so _build_schedule resolves concrete ids during replay.
    head = (
        f"event {t}: alloc {event.object_id} class {sc.name} "
        f"segment @{seg.start_page} slot {slot} address {address}",
    )
    f_peak, f_waste, f_log = dfs(t + 1, segments, live, tail)
    del live[event.object_id]
    return (f_peak, added + f_waste, head + f_log)


def _alloc_new_segment(t, event, ci, sc, start, segments, live, tail, dfs,
                       page_size):
    end = start + sc.run_pages
    if start < tail and end > tail:
        return None  # would straddle the tail instead of filling one hole
    seg_id = max((s.seg_id for s in segments), default=-1) + 1
    seg = Segment(seg_id, ci, start, end, sc.slot_size, sc.run_pages)
    if not _slot_aligned(seg, 0, event.alignment, page_size):
        return None
    new_segments = tuple(sorted(segments + (seg,), key=lambda s: s.start_page))
    new_tail = max(tail, end)
    address = seg.slot_address(0, page_size)
    live[event.object_id] = (seg_id, 0)
    added = sc.slot_size - event.size
    head = (
        f"event {t}: alloc {event.object_id} NEW class {sc.name} "
        f"segment @{start} pages [{start},{end}) slot 0 address {address}",
    )
    f_peak, f_waste, f_log = dfs(t + 1, new_segments, live, new_tail)
    del live[event.object_id]
    # The suffix peak stores an absolute tail-page high-water mark; the tail
    # may shrink later, so take the max rather than adding growth.
    return (max(new_tail, f_peak), added + f_waste, head + f_log)


def _free_transition(t, event, segments, live, tail, dfs, classes, sizes):
    seg_id, slot_index = live.pop(event.object_id)
    freed_seg = next(s for s in segments if s.seg_id == seg_id)
    sc = classes[freed_seg.class_index]
    logs = [
        f"event {t}: free {event.object_id} "
        f"-> segment @{freed_seg.start_page} slot {slot_index}"
    ]
    drained = [s for s in segments
               if s.seg_id == seg_id and not _still_occupied(s, live)]
    if drained:
        # Immediate return is dominant: it never raises the historical peak
        # and leaves at least as many placement options as retaining the
        # empty segment.
        drained_ids = {s.seg_id for s in drained}
        segments = tuple(s for s in segments if s.seg_id not in drained_ids)
        new_tail = max((s.end_page for s in segments), default=0)
        for seg in drained:
            logs.append(
                f"event {t}: return segment @{seg.start_page} "
                f"pages [{seg.start_page},{seg.end_page}) "
                f"tail {tail} -> {new_tail}"
            )
        tail = new_tail
    f_peak, f_waste, f_log = dfs(t + 1, segments, live, tail)
    live[event.object_id] = (seg_id, slot_index)
    return (f_peak, f_waste, tuple(logs) + f_log)


def _build_schedule(trace: Sequence, classes: Sequence[SizeClass],
                    page_size: int, peak: int, waste: int,
                    actions: List[str]) -> Schedule:
    """Replay the winning action log to materialise an inspectable Schedule.

    The time-integral diagnostic is recomputed here from the trace and the
    chosen class of every allocation, keeping it out of the DP state.
    """
    schedule = Schedule(
        peak_pages=peak,
        peak_page_index=peak - 1,
        cumulative_slot_waste=waste,
    )
    # DP states canonicalise segment ids by geometry; the action log therefore
    # identifies segments by their start page ("@<start>").  Replay assigns
    # concrete monotonic ids at each NEW event and rewrites the log lines.
    segments: Dict[int, Segment] = {}
    sid_at_start: Dict[int, int] = {}
    next_sid = 0
    rendered: List[str] = []
    for line in actions:
        if " NEW " in line:
            rng = line.split("pages [", 1)[1].split(")", 1)[0]
            a, b = (int(x) for x in rng.split(","))
            name = line.split("class ", 1)[1].split(" ", 1)[0]
            ci = next(i for i, sc in enumerate(classes) if sc.name == name)
            sc = classes[ci]
            ev = int(line.split("event ", 1)[1].split(":", 1)[0])
            sid = next_sid
            next_sid += 1
            sid_at_start[a] = sid
            segments[sid] = Segment(sid, ci, a, b, sc.slot_size, sc.run_pages)
            schedule.creations.append((ev, sid))
            obj = line.split("alloc ", 1)[1].split(" ", 1)[0]
            slot = int(line.split("slot ", 1)[1].split(" ", 1)[0])
            schedule.segment_by_alloc[obj] = (sid, slot)
            schedule.addresses[obj] = segments[sid].slot_address(
                slot, page_size
            )
            rendered.append(line.replace(f"segment @{a}", f"segment {sid}"))
        elif line.split(": ", 1)[1].startswith("alloc "):
            obj = line.split("alloc ", 1)[1].split(" ", 1)[0]
            start = int(line.split("segment @", 1)[1].split(" ", 1)[0])
            slot = int(line.split("slot ", 1)[1].split(" ", 1)[0])
            sid = sid_at_start[start]
            schedule.segment_by_alloc[obj] = (sid, slot)
            schedule.addresses[obj] = segments[sid].slot_address(
                slot, page_size
            )
            rendered.append(line.replace(f"segment @{start}",
                                         f"segment {sid}"))
        elif "return segment" in line:
            ev = int(line.split("event ", 1)[1].split(":", 1)[0])
            start = int(line.split("return segment @", 1)[1].split(" ", 1)[0])
            sid = sid_at_start.pop(start)
            schedule.returns.append((ev, sid))
            rendered.append(line.replace(f"segment @{start}",
                                         f"segment {sid}"))
        else:  # plain free line
            start = int(line.split("segment @", 1)[1].split(" ", 1)[0])
            sid = sid_at_start[start]
            rendered.append(line.replace(f"segment @{start}",
                                         f"segment {sid}"))
    schedule.actions = rendered
    schedule.segments = dict(segments)
    schedule.size_waste_time_integral = _compute_integral(
        trace, schedule, classes
    )
    return schedule


def _compute_integral(trace: Sequence, schedule: Schedule,
                      classes: Sequence[SizeClass]) -> int:
    """Sum of live in-slot waste after every event (time integral in events)."""
    sizes = _alloc_sizes(trace)
    live_waste = 0
    integral = 0
    for event in trace:
        if isinstance(event, Allocation):
            sid, _ = schedule.segment_by_alloc[event.object_id]
            sc = classes[schedule.segments[sid].class_index]
            live_waste += sc.slot_size - event.size
        else:
            sid, _ = schedule.segment_by_alloc[event.object_id]
            sc = classes[schedule.segments[sid].class_index]
            live_waste -= sc.slot_size - sizes[event.object_id]
        integral += live_waste
    return integral


# ---------------------------------------------------------------------------
# Independent replay validator
# ---------------------------------------------------------------------------

def replay_and_verify(
    trace: Sequence,
    schedule: Schedule,
    classes: Sequence[SizeClass],
    page_size: int = 4096,
) -> None:
    """Re-walk ``trace`` against ``schedule`` and assert every rule.

    Raises ``AssertionError`` on any violation.  Checks class eligibility and
    alignment, slot capacity and no double use, address stability, legal
    return timing (only fully drained segments), non-overlapping placement
    inside free holes, correct tail shrinking, the recorded peak, and both
    waste totals.
    """
    classes = tuple(classes)
    active: Dict[int, Segment] = {}
    occupied: Dict[int, set] = {}
    live: Dict[str, Tuple[int, int]] = {}
    tail = 0
    observed_peak = 0
    returns_by_event: Dict[int, set] = {}
    for ev, sid in schedule.returns:
        returns_by_event.setdefault(ev, set()).add(sid)
    sizes = _alloc_sizes(trace)
    per_alloc_waste = 0
    live_waste = 0
    integral = 0

    for t, event in enumerate(trace):
        # First materialise any segment created at this event: it must land in
        # a currently free hole (or exactly at the current tail).
        for ev, sid in schedule.creations:
            if ev != t:
                continue
            seg = schedule.segments[sid]
            snapshot = inspect_free_space(tuple(active.values()), tail)
            if seg.start_page == tail:
                assert seg.end_page >= tail
            else:
                assert any(hs <= seg.start_page
                           and seg.end_page <= he
                           for hs, he in snapshot.holes), \
                    f"segment {sid} created outside a free hole"
            assert seg.run_pages == classes[seg.class_index].run_pages
            assert seg.slot_size == classes[seg.class_index].slot_size
            active[sid] = seg
            occupied[sid] = set()
            tail = max(tail, seg.end_page)

        if isinstance(event, Allocation):
            assert event.object_id in schedule.segment_by_alloc, \
                f"no placement recorded for {event.object_id}"
            sid, slot = schedule.segment_by_alloc[event.object_id]
            assert sid in active, f"segment {sid} not active at event {t}"
            seg = active[sid]
            sc = classes[seg.class_index]
            assert sc.slot_size >= event.size, "object does not fit slot"
            assert slot < _slot_capacity(seg, page_size), "slot beyond capacity"
            assert slot not in occupied[sid], "slot already occupied"
            address = seg.slot_address(slot, page_size)
            assert address % event.alignment == 0, "alignment violated"
            assert schedule.addresses[event.object_id] == address, \
                "recorded address disagrees with segment geometry"
            occupied[sid].add(slot)
            live[event.object_id] = (sid, slot)
            added = sc.slot_size - event.size
            per_alloc_waste += added
            live_waste += added
        else:
            assert event.object_id in live, \
                f"free of non-live object {event.object_id}"
            sid, slot = live.pop(event.object_id)
            assert slot in occupied[sid], "freeing an unoccupied slot"
            occupied[sid].remove(slot)
            sc = classes[active[sid].class_index]
            live_waste -= sc.slot_size - sizes[event.object_id]

        integral += live_waste
        observed_peak = max(observed_peak, tail)

        drained_now = {sid for sid in active if not occupied[sid]}
        returned_now = returns_by_event.get(t, set())
        assert drained_now == returned_now, (
            f"event {t}: drained {sorted(drained_now)} != "
            f"returned {sorted(returned_now)}"
        )
        for sid in returned_now:
            active.pop(sid)
            del occupied[sid]
        if active:
            tail = max(s.end_page for s in active.values())
        else:
            tail = 0

    assert observed_peak == schedule.peak_pages, "peak mismatch"
    assert per_alloc_waste == schedule.cumulative_slot_waste, "waste mismatch"
    assert integral == schedule.size_waste_time_integral, "integral mismatch"
    expected_index = schedule.peak_pages - 1 if schedule.peak_pages else -1
    assert schedule.peak_page_index == expected_index, "peak index mismatch"
    # Segments still active at the end must never have been returned.
    returned_ids = {sid for _, sid in schedule.returns}
    assert not (set(active) & returned_ids), "active segment marked returned"
    assert set(schedule.segments) == set(active) | returned_ids
