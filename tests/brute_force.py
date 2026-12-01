"""Naive brute-force reference planner, deliberately independent of the
production engine's pruning and canonicalisation.

It enumerates, without any dominance cuts, every eligible class, every free
aligned slot of every segment of that class, and every hole/tail start for a
new segment, returning the lexicographically minimum (peak, cumulative waste).
Used only by tests/test_bruteforce.py to cross-check simulate().
"""

from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

from slab_alloc.model import Allocation, Free, Segment, SizeClass


def brute_force(trace: Sequence, classes: Sequence[SizeClass],
                page_size: int = 4096):
    classes = tuple(classes)
    n_allocs = sum(isinstance(e, Allocation) for e in trace)
    best = {"key": None}

    def capacity(seg: Segment) -> int:
        return seg.run_pages * page_size // seg.slot_size

    def aligned(seg: Segment, slot: int, alignment: int) -> bool:
        return (seg.start_page * page_size + slot * seg.slot_size) % \
            alignment == 0

    def holes(segments: Tuple[Segment, ...], tail: int):
        out = []
        cursor = 0
        for seg in sorted(segments, key=lambda s: s.start_page):
            if seg.start_page > cursor:
                out.append((cursor, seg.start_page))
            cursor = seg.end_page
        if cursor < tail:
            out.append((cursor, tail))
        return out

    def rec(t, segments, live, tail, peak, waste):
        if best["key"] is not None and peak > best["key"][0]:
            # Pure prefix bound: the historical peak never decreases.
            return
        if t == len(trace):
            if best["key"] is None or (peak, waste) < best["key"]:
                best["key"] = (peak, waste)
            return
        event = trace[t]
        if isinstance(event, Free):
            seg_id, slot = live.pop(event.object_id)
            drained = [s for s in segments if s.seg_id == seg_id
                       and not any(sid == s.seg_id
                                   for sid, _ in live.values())]
            if drained:
                ids = {s.seg_id for s in drained}
                kept = tuple(s for s in segments if s.seg_id not in ids)
                new_tail = max((s.end_page for s in kept), default=0)
                rec(t + 1, kept, live, new_tail, peak, waste)
            else:
                rec(t + 1, segments, live, tail, peak, waste)
            live[event.object_id] = (seg_id, slot)
            return

        if event.alignment > page_size:
            return
        moved = False
        next_id = max((s.seg_id for s in segments), default=-1) + 1
        for ci, sc in enumerate(classes):
            if sc.slot_size < event.size:
                continue
            for seg in [s for s in segments if s.class_index == ci]:
                occupied = {k for sid, k in live.values()
                            if sid == seg.seg_id}
                for k in range(min(capacity(seg), n_allocs * 2 + 2)):
                    if k in occupied or not aligned(seg, k, event.alignment):
                        continue
                    moved = True
                    live[event.object_id] = (seg.seg_id, k)
                    rec(t + 1, segments, live, tail, peak,
                        waste + sc.slot_size - event.size)
                    del live[event.object_id]
            starts = [s for s, e in holes(segments, tail)
                      if e - s >= sc.run_pages]
            starts.append(tail)
            for start in dict.fromkeys(starts):
                end = start + sc.run_pages
                if start < tail and end > tail:
                    continue
                seg = Segment(next_id, ci, start, end, sc.slot_size,
                              sc.run_pages)
                if not aligned(seg, 0, event.alignment):
                    continue
                moved = True
                new_segments = tuple(sorted(segments + (seg,),
                                            key=lambda s: s.start_page))
                new_tail = max(tail, end)
                live[event.object_id] = (next_id, 0)
                rec(t + 1, new_segments, live, new_tail,
                    max(peak, new_tail),
                    waste + sc.slot_size - event.size)
                del live[event.object_id]
                next_id += 1
        if not moved:
            return

    rec(0, (), {}, 0, 0, 0)
    if best["key"] is None:
        return None
    return best["key"]
