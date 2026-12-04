"""Buffer birth/death table and segment-by-segment recomputation.

Memory is measured in scalar elements.  A segment is one of:

* segment ``0``  — program start: every distinct underlying input buffer is
  born (shared ``buffer_id`` values are counted once);
* segment ``s`` (``1..M``) — one compiled action (a layout copy or a kernel
  multiplication).  The action's persistent allocations (copy destination or
  multiplication output) and its transient kernel workspace are all counted
  in the segment peak while the action's inputs are still live;
* segment ``M+1`` — program end: the surviving result buffer(s) are released.

A buffer dies at the end of the segment of its *last read* across the whole
action sequence (the rule: the last reference may only be released after the
step that uses it completes).  The table stores enough events
(``born`` / ``died`` / ``workspace``) that the whole memory trajectory can be
replayed independently.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .model import PlanRequest


INIT_SEGMENT = 0
END_KIND = "end"


@dataclass(frozen=True)
class BufferEvent:
    """A buffer born during a segment."""

    buffer_id: str
    size: int
    role: str  # "input" | "copy" | "output"

    def to_dict(self) -> dict:
        return {"buffer_id": self.buffer_id, "size": self.size, "role": self.role}


@dataclass(frozen=True)
class DeathEvent:
    """A buffer released at the end of a segment."""

    buffer_id: str
    size: int
    death_segment: int
    last_read_segment: int

    def to_dict(self) -> dict:
        return {
            "buffer_id": self.buffer_id,
            "size": self.size,
            "death_segment": self.death_segment,
            "last_read_segment": self.last_read_segment,
        }


@dataclass(frozen=True)
class SegmentRecord:
    segment: int
    kind: str  # "init" | "copy" | "mul" | "end"
    title: str
    step_id: Optional[str]
    born: Tuple[BufferEvent, ...]
    died: Tuple[DeathEvent, ...]
    workspace: int
    live_before: int
    live_after: int
    peak_in_segment: int
    peak_so_far: int
    live_buffer_ids_after: Tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "segment": self.segment,
            "kind": self.kind,
            "title": self.title,
            "step_id": self.step_id,
            "born": [e.to_dict() for e in self.born],
            "died": [e.to_dict() for e in self.died],
            "workspace": self.workspace,
            "live_before": self.live_before,
            "live_after": self.live_after,
            "peak_in_segment": self.peak_in_segment,
            "peak_so_far": self.peak_so_far,
            "live_buffer_ids_after": list(self.live_buffer_ids_after),
        }


@dataclass(frozen=True)
class BufferLifecycle:
    buffer_id: str
    size: int
    role: str
    born_segment: int
    death_segment: int  # segment at whose end it is released; M+1 = program end
    read_segments: Tuple[int, ...]
    references: Tuple[str, ...]  # human labels of views/steps referencing it

    def to_dict(self) -> dict:
        return {
            "buffer_id": self.buffer_id,
            "size": self.size,
            "role": self.role,
            "born_segment": self.born_segment,
            "death_segment": self.death_segment,
            "read_segments": list(self.read_segments),
            "references": list(self.references),
        }


@dataclass(frozen=True)
class ReplayRow:
    segment: int
    live_before: int
    born_sum: int
    workspace: int
    died_sum: int
    live_after: int
    peak_in_segment: int


@dataclass(frozen=True)
class ReplayResult:
    rows: Tuple[ReplayRow, ...]
    peak: int

    def matches(self, table: "MemoryTable") -> bool:
        if len(self.rows) != len(table.segments):
            return False
        for row, seg in zip(self.rows, table.segments):
            if (
                row.segment != seg.segment
                or row.live_before != seg.live_before
                or row.live_after != seg.live_after
                or row.peak_in_segment != seg.peak_in_segment
            ):
                return False
        return self.peak == table.peak


@dataclass(frozen=True)
class MemoryTable:
    segments: Tuple[SegmentRecord, ...]
    lifecycle: Tuple[BufferLifecycle, ...]
    peak: int
    action_count: int

    def replay(self) -> ReplayResult:
        return replay_segments(self.segments)

    def verify(self) -> None:
        """Replay the event table and raise AssertionError on inconsistency."""
        result = self.replay()
        if not result.matches(self):
            raise AssertionError("memory table replay does not match recorded trajectory")
        # Every death must correspond to a buffer that is actually live.
        live: set[str] = set()
        for seg in self.segments:
            for ev in seg.born:
                if ev.buffer_id in live:
                    raise AssertionError(f"buffer {ev.buffer_id} born twice")
                live.add(ev.buffer_id)
            for death in seg.died:
                if death.buffer_id not in live:
                    raise AssertionError(
                        f"segment {seg.segment}: release of {death.buffer_id} "
                        "that is not live"
                    )
                live.discard(death.buffer_id)
        if live:
            raise AssertionError(f"buffers still live after final segment: {sorted(live)}")

    def to_dict(self) -> dict:
        return {
            "peak": self.peak,
            "action_count": self.action_count,
            "segments": [s.to_dict() for s in self.segments],
            "lifecycle": [b.to_dict() for b in self.lifecycle],
        }


def replay_segments(segments: Sequence[SegmentRecord]) -> ReplayResult:
    """Recompute the memory trajectory purely from birth/death/workspace events."""
    live = 0
    rows: List[ReplayRow] = []
    peak = 0
    for seg in segments:
        born_sum = sum(e.size for e in seg.born)
        died_sum = sum(d.size for d in seg.died)
        peak_in_segment = live + born_sum + seg.workspace
        live_after = live + born_sum - died_sum
        if live_after < 0:
            raise AssertionError(f"segment {seg.segment}: negative live memory")
        rows.append(
            ReplayRow(
                segment=seg.segment,
                live_before=live,
                born_sum=born_sum,
                workspace=seg.workspace,
                died_sum=died_sum,
                live_after=live_after,
                peak_in_segment=peak_in_segment,
            )
        )
        peak = max(peak, peak_in_segment)
        live = live_after
    return ReplayResult(rows=tuple(rows), peak=peak)


# ---------------------------------------------------------------------------
# Construction from compiled actions (see compile.py for Action)
# ---------------------------------------------------------------------------

def build_memory_table(request: PlanRequest, actions: Sequence[object]) -> MemoryTable:
    """Build the birth/death table for an ordered action sequence.

    Each action must expose the :class:`~matrix_chain_planner.compile.Action`
    attributes used below (``segment``, ``kind``, ``title``, ``step_id``,
    ``born``, ``workspace``, ``reads``).
    """
    initial = request.initial_buffers()
    sizes: Dict[str, int] = {b.buffer_id: b.size for b in initial}
    roles: Dict[str, str] = {b.buffer_id: "input" for b in initial}
    born_segment: Dict[str, int] = {b.buffer_id: INIT_SEGMENT for b in initial}
    references: Dict[str, List[str]] = {b.buffer_id: [f"input:{b.buffer_id}"] for b in initial}

    for action in actions:
        for ev in action.born:
            sizes[ev.buffer_id] = ev.size
            roles[ev.buffer_id] = ev.role
            born_segment[ev.buffer_id] = action.segment
            references.setdefault(ev.buffer_id, []).append(f"born:{action.step_id}")

    read_segments: Dict[str, List[int]] = {}
    read_refs: Dict[str, List[str]] = {}
    for action in actions:
        for bid in action.reads:
            read_segments.setdefault(bid, []).append(action.segment)
            read_refs.setdefault(bid, []).append(action.step_id)
            if bid not in sizes:
                raise AssertionError(f"action {action.step_id} reads unknown buffer {bid}")

    last_read: Dict[str, int] = {
        bid: max(segs) for bid, segs in read_segments.items()
    }
    end_segment = len(actions) + 1

    segments: List[SegmentRecord] = []

    # Segment 0: all initial input buffers are born.
    init_born = tuple(
        BufferEvent(buffer_id=b.buffer_id, size=b.size, role="input")
        for b in sorted(initial, key=lambda b: b.buffer_id)
    )
    init_total = sum(b.size for b in initial)
    segments.append(
        SegmentRecord(
            segment=INIT_SEGMENT,
            kind="init",
            title="program start: input buffers",
            step_id=None,
            born=init_born,
            died=(),
            workspace=0,
            live_before=0,
            live_after=init_total,
            peak_in_segment=init_total,
            peak_so_far=init_total,
            live_buffer_ids_after=tuple(sorted(b.buffer_id for b in initial)),
        )
    )

    live_ids = {b.buffer_id for b in initial}
    peak_so_far = init_total

    for action in actions:
        seg_no = action.segment
        live_before_size = sum(sizes[bid] for bid in live_ids)
        born_events = tuple(action.born)
        born_persistent_sum = sum(e.size for e in born_events)
        peak_in_segment = live_before_size + born_persistent_sum + action.workspace
        peak_so_far = max(peak_so_far, peak_in_segment)

        deaths: List[DeathEvent] = []
        for bid in sorted(live_ids, key=lambda x: x):
            if last_read.get(bid) == seg_no:
                deaths.append(
                    DeathEvent(
                        buffer_id=bid,
                        size=sizes[bid],
                        death_segment=seg_no,
                        last_read_segment=seg_no,
                    )
                )
        died_ids = {d.buffer_id for d in deaths}

        # Newly born buffers become live for the post-segment state (an action
        # never reads its own output, so none of them die in this segment).
        live_ids.update(e.buffer_id for e in born_events)
        live_ids.difference_update(died_ids)

        live_after_size = sum(sizes[bid] for bid in live_ids)
        segments.append(
            SegmentRecord(
                segment=seg_no,
                kind=action.kind,
                title=action.title,
                step_id=action.step_id,
                born=born_events,
                died=tuple(deaths),
                workspace=action.workspace,
                live_before=live_before_size,
                live_after=live_after_size,
                peak_in_segment=peak_in_segment,
                peak_so_far=peak_so_far,
                live_buffer_ids_after=tuple(sorted(live_ids)),
            )
        )

    # End segment: everything still live (normally just the chain result).
    end_deaths = tuple(
        DeathEvent(
            buffer_id=bid,
            size=sizes[bid],
            death_segment=end_segment,
            last_read_segment=last_read.get(bid, end_segment),
        )
        for bid in sorted(live_ids)
    )
    end_live = sum(sizes[bid] for bid in live_ids)
    segments.append(
        SegmentRecord(
            segment=end_segment,
            kind=END_KIND,
            title="program end: retain result",
            step_id=None,
            born=(),
            died=end_deaths,
            workspace=0,
            live_before=end_live,
            live_after=0,
            peak_in_segment=end_live,
            peak_so_far=peak_so_far,
            live_buffer_ids_after=(),
        )
    )

    lifecycle = tuple(
        BufferLifecycle(
            buffer_id=bid,
            size=sizes[bid],
            role=roles[bid],
            born_segment=born_segment[bid],
            death_segment=last_read.get(bid, end_segment) if bid in last_read else end_segment,
            read_segments=tuple(read_segments.get(bid, ())),
            references=tuple(list(references.get(bid, [])) + list(read_refs.get(bid, []))),
        )
        for bid in sorted(sizes)
    )

    table = MemoryTable(
        segments=tuple(segments),
        lifecycle=lifecycle,
        peak=peak_so_far,
        action_count=len(actions),
    )
    table.verify()
    return table
