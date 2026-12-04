"""Exclusive CPU-time accounting for uncertain stack-switch timelines.

Model
-----
A :class:`Problem` describes a monitoring window ``[start, end)`` whose
instants are the integers ``start .. end-1``, a set of threads, and a set of
sampling collectors.

Each thread has an ordered sequence of stack-switch events.  Event ``i`` may
happen at any integer instant in ``[lo_i, hi_i]``; the actual instants are
unknown but strictly increasing.  At its instant the event makes its ``stack``
the thread's current stack.  Before the first event the thread's stack is
``thread.initial_stack``; after the last event the last event's stack stays
until the window ends.  A stack is either running -- an ordered frame list
``top -> ... -> bottom`` -- or asleep (an empty tuple).

Over an interval ``[a, b)`` of the window the thread executes only the top
frame of a running stack.  The exclusive CPU time credited to a function is
``b - a`` exactly when that function is the current stack's top frame.
Recursive occurrences of the same function below the top frame are never
credited, and intervals spent on a sleeping stack are credited to nobody.

Sampling: a collector has a period ``P`` and a finite tuple of candidate
phases.  For a chosen phase ``phi`` its ticks are ``phi + k * P``.  Every
thread of one collector shares the same phase; different collectors choose
independently.  A :class:`Sample` records one observation at tick index
``k``: either only the top frame (``mode="top"``) or the complete frame list
(``mode="full"``).  A tick whose thread is asleep, or whose current frames do
not match the observation, makes the assignment infeasible.  The stack
established by an event at instant ``t`` is in force from ``t`` onward
(left-closed segments), so a tick exactly at ``t`` observes the new stack.

For target functions ``A`` and ``B`` the module maximises and minimises
``exclusive_time(A) - exclusive_time(B)`` over every assignment of event
instants and collector phases that is consistent with the event ranges, the
strict event ordering and every sample.  Both extremes are returned together
with a witness (one realised timeline per thread and the chosen phase per
collector) so the result can be re-checked by hand.

Only the standard library is used; the solver is exact for integer instants
and is intended for the modest event/sample counts of a duty-desk review.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

__all__ = [
    "Collector",
    "Event",
    "Sample",
    "Segment",
    "Thread",
    "Problem",
    "ThreadSolution",
    "Witness",
    "Result",
    "InfeasibleProblemError",
    "account",
    "difference_bounds",
    "format_witness",
    "verify_witness",
]

Stack = Tuple[str, ...]


class InfeasibleProblemError(Exception):
    """Raised when no event-time/phase assignment satisfies every input."""


def _stack(value) -> Stack:
    """Normalise a stack specification to a tuple of frame names.

    An empty tuple means a sleeping stack; a non-empty tuple is a running
    stack whose first element is the top frame.
    """
    if value is None:
        return ()
    if isinstance(value, str):
        raise TypeError("a stack must be a sequence of frame names, not a str")
    try:
        frames = tuple(value)
    except TypeError as exc:  # pragma: no cover - defensive
        raise TypeError("a stack must be a sequence of frame names") from exc
    for frame in frames:
        if not isinstance(frame, str):
            raise TypeError("frame names must be strings")
        if not frame:
            raise ValueError("frame names must be non-empty strings")
    return frames


def _require_int(name: str, value) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")


def _require_str(name: str, value) -> None:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")


# ---------------------------------------------------------------------------
# Input model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Collector:
    """A sampler: ticks at ``phase + k * period`` for a chosen phase."""

    collector_id: str
    period: int
    phases: Tuple[int, ...]

    def __post_init__(self) -> None:
        _require_str("collector_id", self.collector_id)
        _require_int("period", self.period)
        if self.period <= 0:
            raise ValueError("collector period must be positive")
        object.__setattr__(self, "phases", tuple(self.phases))
        if not self.phases:
            raise ValueError("a collector needs at least one candidate phase")
        for phase in self.phases:
            _require_int("phase", phase)


@dataclass(frozen=True)
class Event:
    """A stack switch whose instant may be anywhere in ``[lo, hi]``."""

    stack: Stack
    lo: int
    hi: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "stack", _stack(self.stack))
        _require_int("event lo", self.lo)
        _require_int("event hi", self.hi)
        if self.lo > self.hi:
            raise ValueError("event lo must not exceed hi")


@dataclass(frozen=True)
class Sample:
    """One observation made at tick index ``tick_index``.

    ``mode="top"`` identifies only the top frame, so ``frames`` has exactly
    one element.  ``mode="full"`` identifies the complete frame list.
    """

    tick_index: int
    mode: str
    frames: Stack

    def __post_init__(self) -> None:
        _require_int("sample tick_index", self.tick_index)
        if self.mode not in ("top", "full"):
            raise ValueError("sample mode must be 'top' or 'full'")
        object.__setattr__(self, "frames", _stack(self.frames))
        if not self.frames:
            raise ValueError("a sample must identify at least one frame")
        if self.mode == "top" and len(self.frames) != 1:
            raise ValueError("a top-mode sample must list exactly one frame")


@dataclass(frozen=True)
class Thread:
    """A thread's initial stack, ordered events, and observations."""

    thread_id: str
    collector_id: Optional[str]
    initial_stack: Stack
    events: Tuple[Event, ...]
    samples: Tuple[Sample, ...] = ()

    def __post_init__(self) -> None:
        _require_str("thread_id", self.thread_id)
        if self.collector_id is not None:
            _require_str("thread collector_id", self.collector_id)
        object.__setattr__(self, "initial_stack", _stack(self.initial_stack))
        object.__setattr__(self, "events", tuple(self.events))
        object.__setattr__(self, "samples", tuple(self.samples))
        for event in self.events:
            if not isinstance(event, Event):
                raise TypeError("thread events must be Event instances")
        for sample in self.samples:
            if not isinstance(sample, Sample):
                raise TypeError("thread samples must be Sample instances")
        if self.samples and self.collector_id is None:
            raise ValueError("a sampled thread must name a collector")


@dataclass(frozen=True)
class Problem:
    """A whole review: one window, collectors, threads, and two targets."""

    start: int
    end: int
    target_a: str
    target_b: str
    collectors: Tuple[Collector, ...]
    threads: Tuple[Thread, ...]

    def __post_init__(self) -> None:
        _require_int("window start", self.start)
        _require_int("window end", self.end)
        if self.start >= self.end:
            raise ValueError("window must satisfy start < end")
        _require_str("target_a", self.target_a)
        _require_str("target_b", self.target_b)
        object.__setattr__(self, "collectors", tuple(self.collectors))
        object.__setattr__(self, "threads", tuple(self.threads))

        collector_ids = set()
        for collector in self.collectors:
            if not isinstance(collector, Collector):
                raise TypeError("collectors must be Collector instances")
            if collector.collector_id in collector_ids:
                raise ValueError(f"duplicate collector id {collector.collector_id!r}")
            collector_ids.add(collector.collector_id)

        thread_ids = set()
        for thread in self.threads:
            if not isinstance(thread, Thread):
                raise TypeError("threads must be Thread instances")
            if thread.thread_id in thread_ids:
                raise ValueError(f"duplicate thread id {thread.thread_id!r}")
            thread_ids.add(thread.thread_id)
            if (
                thread.collector_id is not None
                and thread.collector_id not in collector_ids
            ):
                raise ValueError(
                    f"thread {thread.thread_id!r} references unknown collector "
                    f"{thread.collector_id!r}"
                )
            for event in thread.events:
                if not (self.start <= event.lo <= event.hi <= self.end - 1):
                    raise ValueError(
                        f"thread {thread.thread_id!r} has an event range "
                        f"[{event.lo}, {event.hi}] outside the window's "
                        f"integer instants [{self.start}, {self.end - 1}]"
                      )


# ---------------------------------------------------------------------------
# Output model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Segment:
    """A left-closed interval ``[start, end)`` with a constant stack."""

    start: int
    end: int
    stack: Stack

    @property
    def top(self) -> Optional[str]:
        return self.stack[0] if self.stack else None

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class ThreadSolution:
    """One realised timeline for a thread, with its exclusive times."""

    thread_id: str
    collector_id: Optional[str]
    phase: Optional[int]
    event_instants: Tuple[int, ...]
    segments: Tuple[Segment, ...]
    function_times: Dict[str, int]
    time_a: int
    time_b: int
    difference: int


@dataclass(frozen=True)
class Witness:
    """A complete assignment (phases + timelines) achieving one bound."""

    phases: Dict[str, int]
    threads: Tuple[ThreadSolution, ...]
    total_a: int
    total_b: int
    difference: int


@dataclass(frozen=True)
class Result:
    """Reachable bounds of ``time_a - time_b`` and a witness for each end."""

    lower: int
    upper: int
    min_witness: Witness
    max_witness: Witness


# ---------------------------------------------------------------------------
# Core helpers
# ---------------------------------------------------------------------------


def _top(stack: Stack) -> Optional[str]:
    return stack[0] if stack else None


def _contribution(top: Optional[str], target_a: str, target_b: str) -> int:
    return (1 if top == target_a else 0) - (1 if top == target_b else 0)


def _samples_match(samples: Sequence[Sample], stack: Stack) -> bool:
    for sample in samples:
        if sample.mode == "full":
            if tuple(stack) != tuple(sample.frames):
                return False
        else:  # top
            if not stack or stack[0] != sample.frames[0]:
                return False
    return True


def _sample_instants(
    thread: Thread,
    collector: Optional[Collector],
    phase: Optional[int],
    start: int,
    end: int,
) -> Optional[Dict[int, List[Sample]]]:
    """Map every observed instant to its samples, or ``None`` if off-window."""
    by_instant: Dict[int, List[Sample]] = {}
    for sample in thread.samples:
        # A sampled thread always has a collector (validated on Thread).
        assert collector is not None and phase is not None
        instant = phase + sample.tick_index * collector.period
        if not (start <= instant <= end - 1):
            return None
        by_instant.setdefault(instant, []).append(sample)
    return by_instant


def _relax(
    values: List[List[Optional[int]]],
    prevs: List[List[Optional[Tuple[int, int, Tuple[str, int]]]]],
    state: int,
    time_index: int,
    candidate: Optional[int],
    source: Tuple[int, int, Tuple[str, int]],
    minimise: bool,
) -> None:
    if candidate is None:
        return
    current = values[state][time_index]
    if current is None or (candidate < current if minimise else candidate > current):
        values[state][time_index] = candidate
        prevs[state][time_index] = source


def _reconstruct_events(
    state: int,
    time_index: int,
    prevs: List[List[Optional[Tuple[int, int, Tuple[str, int]]]]],
    start: int,
) -> Dict[int, int]:
    """Return a map ``instant -> event index`` for one optimal path."""
    actions: Dict[int, int] = {}
    while time_index > 0:
        entry = prevs[state][time_index]
        assert entry is not None, "broken back-pointer chain"
        prev_state, prev_time, action = entry
        if action[0] == "place":
            actions[start + prev_time] = action[1]
        state, time_index = prev_state, prev_time
    return actions


def _build_solution(
    thread: Thread,
    problem: Problem,
    collector_id: Optional[str],
    phase: Optional[int],
    actions: Dict[int, int],
) -> ThreadSolution:
    events = thread.events
    m = len(events)
    instants: List[Optional[int]] = [None] * m
    for instant, event_index in actions.items():
        instants[event_index] = instant
    ordered = [instant for instant in instants if instant is not None]
    if len(ordered) != m:  # pragma: no cover - defensive
        raise AssertionError("timeline is missing an event instant")

    segments: List[Segment] = []
    cursor = problem.start
    stack = thread.initial_stack
    for event_index, instant in enumerate(instants):
        assert instant is not None
        if instant > cursor:
            segments.append(Segment(cursor, instant, stack))
        cursor = instant
        stack = events[event_index].stack
    if cursor < problem.end:
        segments.append(Segment(cursor, problem.end, stack))

    function_times: Dict[str, int] = {}
    for segment in segments:
        top = _top(segment.stack)
        if top is not None:
            function_times[top] = function_times.get(top, 0) + segment.length
    time_a = function_times.get(problem.target_a, 0)
    time_b = function_times.get(problem.target_b, 0)
    return ThreadSolution(
        thread_id=thread.thread_id,
        collector_id=collector_id,
        phase=phase,
        event_instants=tuple(ordered),
        segments=tuple(segments),
        function_times=dict(function_times),
        time_a=time_a,
        time_b=time_b,
        difference=time_a - time_b,
    )


def _solve_thread_phase(
    thread: Thread,
    collector: Optional[Collector],
    phase: Optional[int],
    problem: Problem,
) -> Tuple[Optional[ThreadSolution], Optional[ThreadSolution]]:
    """Exact min/max-difference timeline for one thread at one phase.

    The dynamic program tracks, instant by instant, how many events have
    been placed.  Integer event instants are strictly increasing, so at most
    one event is placed per instant; state ``j`` at time ``t`` means events
    ``0..j-1`` happened before ``t`` and event ``j`` has not happened yet.
    For each ``(j, t)`` it keeps the minimum and maximum difference reachable
    plus back-pointers used to rebuild witnesses.
    """
    a, b = problem.target_a, problem.target_b
    start, end = problem.start, problem.end
    span = end - start
    events = thread.events
    m = len(events)

    sample_at = _sample_instants(thread, collector, phase, start, end)
    if sample_at is None:
        return None, None

    stack_after: List[Stack] = [thread.initial_stack] + [e.stack for e in events]

    minv: List[List[Optional[int]]] = [[None] * (span + 1) for _ in range(m + 1)]
    maxv: List[List[Optional[int]]] = [[None] * (span + 1) for _ in range(m + 1)]
    minp: List[List[Optional[Tuple[int, int, Tuple[str, int]]]]] = [
        [None] * (span + 1) for _ in range(m + 1)
    ]
    maxp: List[List[Optional[Tuple[int, int, Tuple[str, int]]]]] = [
        [None] * (span + 1) for _ in range(m + 1)
    ]
    minv[0][0] = 0
    maxv[0][0] = 0

    for time_index in range(span):
        instant = start + time_index
        observed = sample_at.get(instant, ())
        for state in range(m + 1):
            if minv[state][time_index] is None:
                continue
            stay_stack = stack_after[state]
            stay_ok = (state == m) or (events[state].hi >= instant + 1)
            if stay_ok and _samples_match(observed, stay_stack):
                add = _contribution(_top(stay_stack), a, b)
                source = (state, time_index, ("stay", 0))
                _relax(
                    minv, minp, state, time_index + 1,
                    minv[state][time_index] + add, source, True,
                )
                _relax(
                    maxv, maxp, state, time_index + 1,
                    maxv[state][time_index] + add, source, False,
                )
            if state < m and events[state].lo <= instant <= events[state].hi:
                place_stack = events[state].stack
                if _samples_match(observed, place_stack):
                    add = _contribution(_top(place_stack), a, b)
                    source = (state, time_index, ("place", state))
                    _relax(
                        minv, minp, state + 1, time_index + 1,
                        minv[state][time_index] + add, source, True,
                    )
                    _relax(
                        maxv, maxp, state + 1, time_index + 1,
                        maxv[state][time_index] + add, source, False,
                    )

    if minv[m][span] is None or maxv[m][span] is None:
        return None, None

    min_actions = _reconstruct_events(m, span, minp, start)
    max_actions = _reconstruct_events(m, span, maxp, start)
    collector_id = thread.collector_id
    min_solution = _build_solution(thread, problem, collector_id, phase, min_actions)
    max_solution = _build_solution(thread, problem, collector_id, phase, max_actions)
    if min_solution.difference != minv[m][span]:  # pragma: no cover - defensive
        raise AssertionError("minimum witness disagrees with DP value")
    if max_solution.difference != maxv[m][span]:  # pragma: no cover - defensive
        raise AssertionError("maximum witness disagrees with DP value")
    return min_solution, max_solution


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def account(problem: Problem) -> Result:
    """Compute the reachable bounds of ``exclusive(A) - exclusive(B)``.

    Raises :class:`InfeasibleProblemError` if no assignment satisfies the
    event ranges, strict ordering, and sample observations.
    """
    if not isinstance(problem, Problem):
        raise TypeError("problem must be a Problem instance")

    collectors = {c.collector_id: c for c in problem.collectors}
    grouped: Dict[Optional[str], List[Thread]] = {}
    for thread in problem.threads:
        grouped.setdefault(thread.collector_id, []).append(thread)

    # Solve every (thread, candidate phase) pair once.
    solutions: Dict[
        str,
        Dict[Optional[int], Tuple[Optional[ThreadSolution], Optional[ThreadSolution]]],
    ] = {}
    for thread in problem.threads:
        collector = collectors.get(thread.collector_id) if thread.collector_id else None
        phases: List[Optional[int]] = [None] if collector is None else list(collector.phases)
        per_phase = {}
        for phase in phases:
            per_phase[phase] = _solve_thread_phase(thread, collector, phase, problem)
        solutions[thread.thread_id] = per_phase

    # Choose, per collector, the phase that optimises the summed thread value.
    chosen_min_phase: Dict[str, int] = {}
    chosen_max_phase: Dict[str, int] = {}
    for collector_id, collector in collectors.items():
        members = grouped.get(collector_id, [])
        valid_phases: List[int] = []
        for phase in collector.phases:
            feasible = all(
                solutions[t.thread_id][phase][0] is not None for t in members
            )
            if feasible:
                valid_phases.append(phase)
        if not valid_phases:
            raise InfeasibleProblemError(
                f"no candidate phase of collector {collector_id!r} satisfies "
                f"every thread's samples"
            )
        if members:
            chosen_min_phase[collector_id] = min(
                valid_phases,
                key=lambda p: (
                    sum(solutions[t.thread_id][p][0].difference for t in members),
                    p,
                ),
            )
            chosen_max_phase[collector_id] = max(
                valid_phases,
                key=lambda p: (
                    sum(solutions[t.thread_id][p][1].difference for t in members),
                    -p,
                ),
            )
        else:
            chosen_min_phase[collector_id] = valid_phases[0]
            chosen_max_phase[collector_id] = valid_phases[0]

    # Threads without a collector must be feasible on their own.
    for thread in grouped.get(None, []):
        if solutions[thread.thread_id][None][0] is None:
            raise InfeasibleProblemError(
                f"thread {thread.thread_id!r} has no feasible event timeline"
            )

    def compose(kind: str) -> Witness:
        thread_solutions: List[ThreadSolution] = []
        for thread in problem.threads:
            if thread.collector_id is None:
                chosen_phase: Optional[int] = None
            else:
                chosen_phase = (
                    chosen_min_phase[thread.collector_id]
                    if kind == "min"
                    else chosen_max_phase[thread.collector_id]
                )
            min_sol, max_sol = solutions[thread.thread_id][chosen_phase]
            solution = min_sol if kind == "min" else max_sol
            if solution is None:  # pragma: no cover - guarded above
                raise InfeasibleProblemError(
                    f"thread {thread.thread_id!r} is infeasible at phase "
                    f"{chosen_phase!r}"
                )
            thread_solutions.append(solution)
        phases = {
            collector_id: (
                chosen_min_phase[collector_id]
                if kind == "min"
                else chosen_max_phase[collector_id]
            )
            for collector_id in collectors
        }
        total_a = sum(s.time_a for s in thread_solutions)
        total_b = sum(s.time_b for s in thread_solutions)
        return Witness(
            phases=phases,
            threads=tuple(thread_solutions),
            total_a=total_a,
            total_b=total_b,
            difference=total_a - total_b,
        )

    min_witness = compose("min")
    max_witness = compose("max")
    return Result(
        lower=min_witness.difference,
        upper=max_witness.difference,
        min_witness=min_witness,
        max_witness=max_witness,
    )


def difference_bounds(problem: Problem) -> Tuple[int, int]:
    """Convenience wrapper returning ``(lower, upper)`` for the difference."""
    result = account(problem)
    return result.lower, result.upper


def format_witness(witness: Witness) -> str:
    """Render a witness as a human-checkable text timeline."""
    newline = chr(10)
    lines = [
        f"difference = {witness.difference}  "
        f"(A total = {witness.total_a}, B total = {witness.total_b})"
    ]
    if witness.phases:
        lines.append(
            "phases: "
            + ", ".join(f"{cid}={phase}" for cid, phase in sorted(witness.phases.items()))
        )
    for solution in witness.threads:
        collector = solution.collector_id if solution.collector_id is not None else "-"
        phase = "none" if solution.phase is None else str(solution.phase)
        lines.append(
            f"thread {solution.thread_id} (collector={collector}, phase={phase}): "
            f"A={solution.time_a}, B={solution.time_b}, "
            f"difference={solution.difference}"
        )
        for index, instant in enumerate(solution.event_instants):
            lines.append(f"  event {index} at {instant}")
        for segment in solution.segments:
            stack = " ".join(segment.stack) if segment.stack else "(sleep)"
            lines.append(
                f"  [{segment.start}, {segment.end}) "
                f"top={_top(segment.stack) or '(sleep)'}  stack: {stack}"
            )
    return newline.join(lines)


def verify_witness(problem: Problem, witness: Witness) -> bool:
    """Independently replay a witness against ``problem``.

    Returns ``True`` only if the assignment is internally consistent: every
    event instant lies in its range and the instants strictly increase,
    each collector's threads share a phase from its candidate list, every
    sample tick lands inside the window and observes the replayed stack,
    and the reported times match a fresh segment walk.  This is a deliberate
    re-implementation used for review, independent of the solver's DP.
    """
    collector_by_id = {c.collector_id: c for c in problem.collectors}
    if set(witness.phases) != set(collector_by_id):
        return False

    for collector_id, phase in witness.phases.items():
        if phase not in collector_by_id[collector_id].phases:
            return False

    if len(witness.threads) != len(problem.threads):
        return False
    by_id = {solution.thread_id: solution for solution in witness.threads}

    total_a = 0
    total_b = 0
    for thread in problem.threads:
        solution = by_id.get(thread.thread_id)
        if solution is None:
            return False
        collector = (
            collector_by_id[thread.collector_id]
            if thread.collector_id is not None
            else None
        )
        expected_phase = witness.phases.get(thread.collector_id)
        if solution.phase != expected_phase:
            return False
        if solution.collector_id != thread.collector_id:
            return False

        instants = solution.event_instants
        if len(instants) != len(thread.events):
            return False
        previous = None
        for instant, event in zip(instants, thread.events):
            if not (event.lo <= instant <= event.hi):
                return False
            if previous is not None and instant <= previous:
                return False
            previous = instant

        # Walk the timeline independently of the solver's segment list.
        replayed = _replay_segments(thread, problem, instants)
        if tuple(solution.segments) != tuple(replayed):
            return False
        function_times = {}
        for segment in replayed:
            top = _top(segment.stack)
            if top is not None:
                function_times[top] = function_times.get(top, 0) + segment.length

        # Every sample must observe the replayed stack at its tick.
        for sample in thread.samples:
            assert collector is not None  # validated on Thread
            instant = expected_phase + sample.tick_index * collector.period
            if not (problem.start <= instant <= problem.end - 1):
                return False
            stack = _stack_at(replayed, instant)
            if stack is None:
                return False
            if sample.mode == "full":
                if tuple(stack) != tuple(sample.frames):
                    return False
            elif not stack or stack[0] != sample.frames[0]:
                return False

        time_a = function_times.get(problem.target_a, 0)
        time_b = function_times.get(problem.target_b, 0)
        if solution.time_a != time_a or solution.time_b != time_b:
            return False
        if solution.function_times != function_times:
            return False
        if solution.difference != time_a - time_b:
            return False
        total_a += time_a
        total_b += time_b

    return (
        witness.total_a == total_a
        and witness.total_b == total_b
        and witness.difference == total_a - total_b
    )


def _replay_segments(
    thread: Thread, problem: Problem, instants: Sequence[int]
) -> List[Segment]:
    segments: List[Segment] = []
    cursor = problem.start
    stack = thread.initial_stack
    for event, instant in zip(thread.events, instants):
        if instant > cursor:
            segments.append(Segment(cursor, instant, stack))
        cursor = instant
        stack = event.stack
    if cursor < problem.end:
        segments.append(Segment(cursor, problem.end, stack))
    return segments


def _stack_at(segments: Sequence[Segment], instant: int) -> Optional[Stack]:
    for segment in segments:
        if segment.start <= instant < segment.end:
            return segment.stack
    return None
