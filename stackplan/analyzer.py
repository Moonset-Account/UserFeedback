"""The occupancy analyzer.

Occupancy model
---------------
Each task owns an ordered stack of live frames.  A *running* task's frames sit
in the running area; when the task is *paused* they move, unchanged, to the
retained (reservation) area.  Both areas are live memory: pausing moves frames,
it does not free them.  At any instant the occupied memory is the sum, over all
tasks, of the sizes of their live frames -- i.e. the running stack *plus* every
still-live paused stack, as required.

Frame lifetime
--------------
* ``enter``  pushes one new frame (a normal call or a callback branch).
* ``tail``   *overwrites* the top frame.  Depth is unchanged; the bytes become
             the callee's frame size while it runs.  The overwritten call's
             return obligation transfers to the replacement frame.
* ``return`` pops exactly one frame, wherever it lives.  A replacement frame's
             single return therefore releases the original call's slot too --
             the slot is released once, never twice.
* ``pause`` / ``resume`` only move frames between areas; they never allocate or
             release bytes.

The analysis records a checkpoint after every event, takes the *first* event at
which total occupancy is maximal, and exposes the per-frame sources at that
instant.  :meth:`Analysis.first_excess` reports the first event where a given
budget is exceeded, which is what verifies an interleaved overflow.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple, Union

from .description import CALLBACK, NORMAL, TAIL, Description
from .errors import (
    CallbackBranchConflict,
    FrameDepthOverflow,
    InvalidEventError,
    OccupancyAssertionError,
    ScheduleError,
    StackUnderflow,
    TaskStateError,
)
from .events import (
    BRANCH,
    ENTER,
    EXIT,
    EXPECT,
    PAUSE,
    RESUME,
    RETURN,
    RUN,
    SPAWN,
    TAIL,
    Event,
    parse_events,
)

RUN_AREA = "run"
RETAINED_AREA = "retained"


@dataclass(frozen=True)
class Frame:
    """One live frame and the call that currently owns it.

    ``depth`` is the 0-based position in the owning task's stack, which keeps
    two live frames of the same recursive call distinguishable.  ``origin``
    explains how the slot came to exist: a plain push, or a tail replacement
    that overwrote a particular frame.
    """

    label: str
    group: Optional[str]
    size: int
    depth: int
    origin: str

    def describe(self) -> str:
        return f"{self.label}@{self.depth}[{self.size}]"


@dataclass(frozen=True)
class TaskCheckpoint:
    name: str
    running: bool
    frames: Tuple[Frame, ...]

    @property
    def area(self) -> str:
        return RUN_AREA if self.running else RETAINED_AREA

    @property
    def size(self) -> int:
        return sum(frame.size for frame in self.frames)


@dataclass(frozen=True)
class Checkpoint:
    """Measured state immediately after the event at ``seq``."""

    seq: int
    event: Event
    total: int
    running_task: Optional[str]
    tasks: Tuple[TaskCheckpoint, ...]

    def task(self, name: str) -> TaskCheckpoint:
        for entry in self.tasks:
            if entry.name == name:
                return entry
        raise KeyError(name)

    def sources(self) -> List[str]:
        out: List[str] = []
        for entry in self.tasks:
            for frame in entry.frames:
                out.append(f"{entry.name}/{entry.area}: {frame.describe()}")
        return out

    def bytes_of(self, name: str) -> int:
        return self.task(name).size


@dataclass(frozen=True)
class Peak:
    """The first instant of maximal occupied memory."""

    seq: int
    event: Event
    total: int
    running_task: Optional[str]
    checkpoint: Checkpoint
    per_task: Tuple[Tuple[str, str, int], ...]

    def sources(self) -> List[str]:
        return self.checkpoint.sources()

    def by_task(self) -> Dict[str, int]:
        return {name: size for name, _area, size in self.per_task}


@dataclass
class TaskSummary:
    """Aggregate figures for one task across the whole trace."""

    name: str
    max_depth: int = 0
    max_own_bytes: int = 0
    max_running_bytes: int = 0
    max_retained_bytes: int = 0
    frames_pushed: int = 0
    frames_returned: int = 0
    tail_replacements: int = 0
    exited: bool = False
    leftovers: Tuple[Frame, ...] = ()

    def to_dict(self) -> dict:
        return {
            "max_depth": self.max_depth,
            "max_own_bytes": self.max_own_bytes,
            "max_running_bytes": self.max_running_bytes,
            "max_retained_bytes": self.max_retained_bytes,
            "frames_pushed": self.frames_pushed,
            "frames_returned": self.frames_returned,
            "tail_replacements": self.tail_replacements,
            "exited": self.exited,
            "leftovers": [frame.describe() for frame in self.leftovers],
        }


@dataclass
class Analysis:
    """Result of :func:`analyze`."""

    description: Description
    events: Tuple[Event, ...]
    checkpoints: Tuple[Checkpoint, ...]
    peak: Peak
    order: Tuple[str, ...]
    summaries: Dict[str, TaskSummary]
    violations: Tuple[str, ...] = ()

    # -- convenience -----------------------------------------------------
    @property
    def peak_bytes(self) -> int:
        return self.peak.total

    def peak_sources(self) -> List[str]:
        return self.peak.sources()

    def task(self, name: str) -> TaskSummary:
        return self.summaries[name]

    def checkpoint(self, seq: int) -> Checkpoint:
        for point in self.checkpoints:
            if point.seq == seq:
                return point
        raise KeyError(seq)

    def totals(self) -> List[Tuple[int, int]]:
        return [(point.seq, point.total) for point in self.checkpoints]

    def first_excess(self, budget: int) -> Optional[Checkpoint]:
        """First checkpoint whose total exceeds ``budget`` bytes, or ``None``."""
        if isinstance(budget, bool) or not isinstance(budget, int):
            raise TypeError("budget must be an integer number of bytes")
        if budget < 0:
            raise ValueError("budget must be >= 0")
        for point in self.checkpoints:
            if point.total > budget:
                return point
        return None

    def to_dict(self) -> dict:
        return {
            "peak_bytes": self.peak.total,
            "peak_seq": self.peak.seq,
            "peak_event": self.peak.event.describe(),
            "peak_running_task": self.peak.running_task,
            "peak_sources": self.peak.sources(),
            "peak_per_task": dict(self.peak.by_task()),
            "tasks": {name: summary.to_dict() for name, summary in self.summaries.items()},
            "violations": list(self.violations),
        }

    def report(self) -> str:
        lines: List[str] = []
        lines.append(f"peak: {self.peak.total} bytes at event #{self.peak.seq} "
                     f"({self.peak.event.describe()})")
        lines.append("  sources:")
        for source in self.peak.sources():
            lines.append(f"    {source}")
        lines.append("tasks:")
        for name in self.order:
            summary = self.summaries[name]
            lines.append(
                f"  {name}: own_max={summary.max_own_bytes}B "
                f"depth_max={summary.max_depth} "
                f"pushed={summary.frames_pushed} "
                f"returned={summary.frames_returned} "
                f"tails={summary.tail_replacements} "
                f"exited={summary.exited}"
            )
        if self.violations:
            lines.append("violations:")
            for violation in self.violations:
                lines.append(f"  ! {violation}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class _TaskState:
    __slots__ = ("name", "frames", "running", "exited")

    def __init__(self, name: str) -> None:
        self.name = name
        self.frames: List[Frame] = []
        self.running = False
        self.exited = False


class _Engine:
    def __init__(self, description: Description) -> None:
        self.desc = description
        self.tasks: Dict[str, _TaskState] = {}
        self.order: List[str] = []
        self.running: Optional[str] = None
        self.checkpoints: List[Checkpoint] = []
        self.returns: Dict[str, int] = {}
        self.pushes: Dict[str, int] = {}
        self.tails: Dict[str, int] = {}
        self.peak_index = 0
        self.peak_total = -1

    # -- lookups ---------------------------------------------------------
    def task(self, name: str) -> _TaskState:
        state = self.tasks.get(name)
        if state is None:
            raise TaskStateError(f"task {name!r} was never spawned")
        return state

    def active(self, event: Event) -> _TaskState:
        if self.running is None:
            raise TaskStateError(
                f"event #{event.seq} ({event.kind}): no task is running"
            )
        return self.tasks[self.running]

    # -- accounting ------------------------------------------------------
    def total(self) -> int:
        return sum(frame.size for state in self.tasks.values() for frame in state.frames)

    def snapshot(self, event: Event) -> None:
        entries = tuple(
            TaskCheckpoint(
                name=state.name,
                running=state.running,
                frames=tuple(state.frames),
            )
            for state in self.tasks.values()
        )
        checkpoint = Checkpoint(
            seq=event.seq,
            event=event,
            total=self.total(),
            running_task=self.running,
            tasks=entries,
        )
        self.checkpoints.append(checkpoint)
        if checkpoint.total > self.peak_total:
            self.peak_total = checkpoint.total
            self.peak_index = len(self.checkpoints) - 1

    # -- callback rule ---------------------------------------------------
    def check_group(self, state: _TaskState, label: str, group: Optional[str], event: Event) -> None:
        if group is None:
            return
        for frame in state.frames:
            if frame.group != group:
                continue
            if self.desc.callback_scope == "strict":
                raise CallbackBranchConflict(
                    f"event #{event.seq}: callback {group!r} is already live in "
                    f"task {state.name!r} as {frame.label!r}; only one branch may "
                    f"run at a time"
                )
            if frame.label != label:
                raise CallbackBranchConflict(
                    f"event #{event.seq}: {label!r} is another branch of callback "
                    f"{group!r}, but {frame.label!r} is already live in task "
                    f"{state.name!r}; only one branch may run at a time"
                )

    # -- stack ops -------------------------------------------------------
    def push(self, state: _TaskState, site, event: Event, origin: str) -> None:
        depth = len(state.frames)
        if depth + 1 > self.desc.max_depth:
            raise FrameDepthOverflow(
                f"event #{event.seq}: entering {site.name!r} would make task "
                f"{state.name!r} {depth + 1} frames deep, past the bound of "
                f"{self.desc.max_depth}"
            )
        group = self.desc.group_of(site.name) if site.kind == NORMAL else None
        self.check_group(state, site.name, group, event)
        state.frames.append(Frame(site.name, group, site.frame_size, depth, origin))
        self.pushes[state.name] = self.pushes.get(state.name, 0) + 1

    # -- event dispatch --------------------------------------------------
    def process(self, event: Event) -> None:
        kind = event.kind

        if kind == SPAWN:
            if event.task in self.tasks:
                raise TaskStateError(
                    f"event #{event.seq}: task {event.task!r} was already spawned"
                )
            state = _TaskState(event.task)
            self.tasks[event.task] = state
            self.order.append(event.task)
            self.returns[event.task] = 0
            self.pushes[event.task] = 0
            self.tails[event.task] = 0
            self.snapshot(event)
            return

        if kind == RUN:
            state = self.task(event.task)
            self._require_idle_for(state, event)
            if state.exited:
                raise TaskStateError(
                    f"event #{event.seq}: task {state.name!r} has exited and cannot run"
                )
            if state.running:
                raise TaskStateError(
                    f"event #{event.seq}: task {state.name!r} is already running"
                )
            if state.frames:
                raise TaskStateError(
                    f"event #{event.seq}: task {state.name!r} still holds "
                    f"{len(state.frames)} retained frame(s); use 'resume' to bring "
                    f"them back, not 'run'"
                )
            state.running = True
            self.running = state.name
            self.snapshot(event)
            return

        if kind == RESUME:
            state = self.task(event.task)
            self._require_idle_for(state, event)
            if state.exited:
                raise TaskStateError(
                    f"event #{event.seq}: task {state.name!r} has exited and cannot resume"
                )
            if state.running:
                raise TaskStateError(
                    f"event #{event.seq}: task {state.name!r} is already running; "
                    f"there are no retained frames to resume"
                )
            if not state.frames:
                raise TaskStateError(
                    f"event #{event.seq}: task {state.name!r} has no retained frames "
                    f"to resume"
                )
            state.running = True
            self.running = state.name
            self.snapshot(event)
            return

        if kind == PAUSE:
            state = self.task(event.task)
            if not state.running or state.name != self.running:
                raise TaskStateError(
                    f"event #{event.seq}: cannot pause {state.name!r}; it is not running"
                )
            state.running = False
            self.running = None
            self.snapshot(event)
            return

        if kind == EXIT:
            state = self.task(event.task)
            if state.running:
                raise TaskStateError(
                    f"event #{event.seq}: task {state.name!r} must be paused or "
                    f"never resumed before it exits"
                )
            if state.exited:
                raise TaskStateError(
                    f"event #{event.seq}: task {state.name!r} already exited"
                )
            if state.frames:
                raise TaskStateError(
                    f"event #{event.seq}: task {state.name!r} still holds "
                    f"{len(state.frames)} live frame(s); every frame must return "
                    f"before exit"
                )
            state.exited = True
            self.snapshot(event)
            return

        if kind == EXPECT:
            measured = self.total()
            if measured != event.amount:
                raise OccupancyAssertionError(
                    f"event #{event.seq}: expected {event.amount} bytes, measured "
                    f"{measured} bytes"
                )
            self.snapshot(event)
            return

        # remaining events act on the running task
        state = self.active(event)

        if kind == ENTER:
            site = self.desc.site(event.call)
            if site.kind == CALLBACK:
                raise TaskStateError(
                    f"event #{event.seq}: {site.name!r} is a callback; choose a "
                    f"branch with 'branch {site.name} BRANCH'"
                )
            if site.kind == TAIL:
                raise TaskStateError(
                    f"event #{event.seq}: {site.name!r} is a tail call; use "
                    f"'tail {site.name}' to overwrite the current frame"
                )
            self.push(state, site, event, origin=f"call->{site.name}")
            self.snapshot(event)
            return

        if kind == TAIL:
            site = self.desc.site(event.call)
            if site.kind == CALLBACK:
                raise TaskStateError(
                    f"event #{event.seq}: {site.name!r} is a callback; a tail call "
                    f"needs one concrete callee"
                )
            if site.kind == NORMAL:
                raise TaskStateError(
                    f"event #{event.seq}: {site.name!r} is a normal call; use "
                    f"'enter {site.name}'"
                )
            if not state.frames:
                raise StackUnderflow(
                    f"event #{event.seq}: task {state.name!r} has no frame to "
                    f"overwrite with tail call {site.name!r}"
                )
            replaced = state.frames[-1]
            # The tail callee takes over the slot: same depth, same return
            # obligation, callee's bytes.  A callback group the slot belonged to
            # stays live -- the callback invocation has not returned, so a
            # different branch still must not be entered (conservative reading
            # of "only one branch runs at a time").
            state.frames[-1] = Frame(
                site.name,
                replaced.group,
                site.frame_size,
                replaced.depth,
                origin=f"tail over {replaced.label}@{replaced.depth}",
            )
            self.tails[state.name] = self.tails.get(state.name, 0) + 1
            self.snapshot(event)
            return

        if kind == BRANCH:
            parent = self.desc.site(event.call)
            if parent.kind != CALLBACK:
                raise TaskStateError(
                    f"event #{event.seq}: {parent.name!r} is a {parent.kind} call, "
                    f"not a callback; it has no branches"
                )
            branch_site = parent.branch(event.branch)
            self.push(state, branch_site, event, origin=f"{parent.name}:{event.branch}")
            self.snapshot(event)
            return

        if kind == RETURN:
            if not state.frames:
                raise StackUnderflow(
                    f"event #{event.seq}: task {state.name!r} has no live frame to "
                    f"return from"
                )
            state.frames.pop()
            self.returns[state.name] = self.returns.get(state.name, 0) + 1
            self.snapshot(event)
            return

        raise InvalidEventError(f"event #{event.seq}: unhandled event {kind!r}")

    def _require_idle_for(self, state: _TaskState, event: Event) -> None:
        if self.running is not None and self.running != state.name:
            raise ScheduleError(
                f"event #{event.seq}: task {state.name!r} cannot run while "
                f"{self.running!r} is still running; pause it first"
            )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def analyze(description: Description, trace: Union[str, Sequence]) -> Analysis:
    """Run ``trace`` against ``description`` and return its occupancy analysis.

    ``trace`` may be a text trace, a list of command strings, or a list of
    :class:`~stackplan.events.Event` objects.  A malformed trace raises a
    :class:`~stackplan.errors.StackPlanError` subclass; a well-formed trace that
    leaves frames unreleased does not raise but records ``violations``.
    """
    if isinstance(trace, (list, tuple)) and trace and all(
        isinstance(item, Event) for item in trace
    ):
        events: List[Event] = list(trace)
    else:
        events = parse_events(trace)
    if not events:
        raise InvalidEventError("the trace is empty")

    engine = _Engine(description)
    for event in events:
        engine.process(event)

    peak_checkpoint = engine.checkpoints[engine.peak_index]
    peak = Peak(
        seq=peak_checkpoint.seq,
        event=peak_checkpoint.event,
        total=peak_checkpoint.total,
        running_task=peak_checkpoint.running_task,
        checkpoint=peak_checkpoint,
        per_task=tuple(
            (entry.name, entry.area, entry.size) for entry in peak_checkpoint.tasks
        ),
    )

    summaries: Dict[str, TaskSummary] = {}
    violations: List[str] = []
    for name in engine.order:
        state = engine.tasks[name]
        summary = TaskSummary(
            name=name,
            max_depth=_max_depth(engine, name),
            max_own_bytes=_max_own(engine, name),
            max_running_bytes=_max_running(engine, name),
            max_retained_bytes=_max_retained(engine, name),
            frames_pushed=engine.pushes.get(name, 0),
            frames_returned=engine.returns.get(name, 0),
            tail_replacements=engine.tails.get(name, 0),
            exited=state.exited,
            leftovers=tuple(state.frames),
        )
        summaries[name] = summary
        if state.frames:
            violations.append(
                f"task {name!r} still holds {len(state.frames)} frame(s) at the end "
                f"of the trace: "
                + ", ".join(frame.describe() for frame in state.frames)
            )
        if not state.exited:
            violations.append(f"task {name!r} never exited")

    return Analysis(
        description=description,
        events=tuple(events),
        checkpoints=tuple(engine.checkpoints),
        peak=peak,
        order=tuple(engine.order),
        summaries=summaries,
        violations=tuple(violations),
    )


def _max_depth(engine: _Engine, name: str) -> int:
    return max(
        (len(point.task(name).frames) for point in engine.checkpoints if _has(engine, point, name)),
        default=0,
    )


def _max_own(engine: _Engine, name: str) -> int:
    return max(
        (point.task(name).size for point in engine.checkpoints if _has(engine, point, name)),
        default=0,
    )


def _max_running(engine: _Engine, name: str) -> int:
    return max(
        (
            point.task(name).size
            for point in engine.checkpoints
            if _has(engine, point, name) and point.task(name).running
        ),
        default=0,
    )


def _max_retained(engine: _Engine, name: str) -> int:
    return max(
        (
            point.task(name).size
            for point in engine.checkpoints
            if _has(engine, point, name) and not point.task(name).running
        ),
        default=0,
    )


def _has(engine: _Engine, point: Checkpoint, name: str) -> bool:
    return any(entry.name == name for entry in point.tasks)
