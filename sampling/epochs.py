"""Epoch construction: cut the timeline at schedule and mapping boundaries.

An epoch is a maximal half-open time interval on which both

1. the thread running on the relevant core (from the schedule), and
2. the virtual-to-physical mapping table,

are constant.  Samples are assigned to the epoch containing their timestamp.
"""

from __future__ import annotations

from typing import Iterable, List, Sequence, Tuple

from .model import AccessSample, Epoch, Mapping, ScheduleSegment


def _merge_intervals(boundaries: Iterable[int]) -> List[Tuple[int, int]]:
    points = sorted(set(boundaries))
    return [(points[i], points[i + 1]) for i in range(len(points) - 1)]


def _validate_segments(
    schedule: Sequence[ScheduleSegment],
    mappings: Sequence[Mapping],
) -> None:
    for segs, name in ((schedule, "schedule"), (mappings, "mapping")):
        if not segs:
            raise ValueError(f"{name} segment list must not be empty")

    # Segment-level contiguity is checked on time intervals.  Multiple
    # mappings may share one interval (one table per segment), so group by
    # (start, end) before checking anything.
    def _check_contiguous(segs, name):
        spans = sorted({(s.start, s.end) for s in segs})
        for prev, cur in zip(spans, spans[1:]):
            if cur[0] < prev[1]:
                raise ValueError(f"{name} segments overlap: {prev} vs {cur}")
            if cur[0] != prev[1]:
                raise ValueError(
                    f"{name} segments are not contiguous: gap between "
                    f"{prev[1]} and {cur[0]}"
                )
        return spans[0][0], spans[-1][1]

    sched_span = _check_contiguous(schedule, "schedule")
    map_span = _check_contiguous(mappings, "mapping")
    if sched_span != map_span:
        raise ValueError(
            f"schedule span {sched_span} and mapping span {map_span} must coincide"
        )

    # Mapping tables inside one segment must not overlap in virtual space.
    by_time: dict = {}
    for m in mappings:
        by_time.setdefault((m.start, m.end), []).append(m)
    for table in by_time.values():
        ordered = sorted(table, key=lambda m: m.vaddr)
        for prev, cur in zip(ordered, ordered[1:]):
            if cur.vaddr < prev.vaddr + prev.length:
                raise ValueError(
                    f"overlapping virtual mappings within one segment: {prev} vs {cur}"
                )


def build_epochs(
    schedule: Sequence[ScheduleSegment],
    mappings: Sequence[Mapping],
    samples: Sequence[AccessSample],
) -> Tuple[Epoch, ...]:
    _validate_segments(schedule, mappings)

    span_start = min(s.start for s in schedule)
    span_end = max(s.end for s in schedule)

    boundaries = {span_start, span_end}
    boundaries.update(s.start for s in schedule)
    boundaries.update(s.end for s in schedule)
    boundaries.update(m.start for m in mappings)
    boundaries.update(m.end for m in mappings)

    sched_sorted = sorted(schedule, key=lambda s: s.start)
    map_sorted = sorted(mappings, key=lambda m: m.start)

    ordered_samples = sorted(samples, key=lambda s: (s.time, s.tid))
    sample_idx = 0

    epochs: List[Epoch] = []
    intervals = _merge_intervals(boundaries)
    prev_identity = None
    for idx, (start, end) in enumerate(intervals):
        seg = next(s for s in sched_sorted if s.start <= start < s.end)
        table = tuple(m for m in map_sorted if m.start <= start < m.end)
        if not table:
            raise ValueError(f"no mapping table covers interval starting at {start}")

        bucket: List[AccessSample] = []
        while sample_idx < len(ordered_samples):
            sample = ordered_samples[sample_idx]
            if sample.time >= end:
                break
            if sample.time < start:
                raise ValueError(
                    f"sample at t={sample.time} falls outside the scheduled timeline"
                )
            if sample.tid != seg.tid:
                raise ValueError(
                    f"sample for tid {sample.tid} at t={sample.time} but tid "
                    f"{seg.tid} is scheduled there"
                )
            bucket.append(sample)
            sample_idx += 1

        # A different (tid, core) assignment is a context switch; this also
        # counts same-thread cross-core migration.
        identity = (seg.tid, seg.core)
        context_switch_in = idx > 0 and identity != prev_identity
        epochs.append(
            Epoch(
                index=idx,
                start=start,
                end=end,
                tid=seg.tid,
                core=seg.core,
                context_switch_in=context_switch_in,
                mappings=table,
                samples=tuple(bucket),
            )
        )
        prev_identity = identity

    if sample_idx != len(ordered_samples):
        raise ValueError("some samples were not assigned to an epoch")

    return tuple(epochs)


def is_target(paddr: int, targets: Sequence) -> bool:
    return any(r.contains(paddr) for r in targets)


def resolve_samples(epochs: Sequence[Epoch]) -> List[Tuple[Epoch, AccessSample, int]]:
    """Translate every sample; returns (epoch, sample, physical address)."""
    resolved: List[Tuple[Epoch, AccessSample, int]] = []
    for epoch in epochs:
        for sample in epoch.samples:
            paddr = epoch.translate(sample.vaddr)
            resolved.append((epoch, sample, paddr))
    return resolved


def count_context_switches(epochs: Sequence[Epoch]) -> int:
    return sum(1 for e in epochs if e.context_switch_in)
