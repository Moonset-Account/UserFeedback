"""Independent brute-force oracle used only by the test-suite.

This deliberately shares no accounting code with ``cpu_accounting``: it
enumerates every legal assignment, replays each timeline from scratch, and
returns the true reachable min/max of ``time_a - time_b``.  It is exponential
on purpose so the solver can be checked on small instances.
"""

from __future__ import annotations

from itertools import product


def _enumerate_instants(ranges):
    """All strictly increasing tuples picking one instant from each range."""
    if not ranges:
        yield ()
        return
    lo, hi = ranges[0]
    for first in range(lo, hi + 1):
        for rest in _enumerate_instants(ranges[1:]):
            if rest and first >= rest[0]:
                continue
            yield (first,) + rest


def _segments(start, end, initial, stacks, instants):
    segs = []
    cursor = start
    stack = initial
    for event_stack, instant in zip(stacks, instants):
        if instant > cursor:
            segs.append((cursor, instant, stack))
        cursor = instant
        stack = event_stack
    if cursor < end:
        segs.append((cursor, end, stack))
    return segs


def _stack_at(segs, instant):
    for a, b, stack in segs:
        if a <= instant < b:
            return stack
    raise AssertionError("instant outside window")


def _matches(stack, mode, frames):
    if mode == "full":
        return tuple(stack) == tuple(frames)
    return bool(stack) and stack[0] == frames[0]


def _candidates(problem):
    thread_ranges = [[(e.lo, e.hi) for e in t.events] for t in problem.threads]
    phase_lists = [
        [(c.collector_id, phi) for phi in c.phases] for c in problem.collectors
    ]
    for instants_per_thread in product(
        *[_enumerate_instants(r) for r in thread_ranges]
    ):
        choices = list(product(*phase_lists)) if phase_lists else [()]
        for chosen in choices:
            yield instants_per_thread, dict(chosen)


def _score(problem, instants_per_thread, phases):
    total = 0
    for thread, instants in zip(problem.threads, instants_per_thread):
        segs = _segments(
            problem.start,
            problem.end,
            thread.initial_stack,
            [e.stack for e in thread.events],
            instants,
        )
        if thread.collector_id is not None:
            collector = next(
                c for c in problem.collectors
                if c.collector_id == thread.collector_id
            )
            phase = phases[thread.collector_id]
            for sample in thread.samples:
                instant = phase + sample.tick_index * collector.period
                if not (problem.start <= instant <= problem.end - 1):
                    return None
                stack = _stack_at(segs, instant)
                if not _matches(stack, sample.mode, sample.frames):
                    return None
        times = {}
        for a, b, stack in segs:
            if stack:
                times[stack[0]] = times.get(stack[0], 0) + (b - a)
        total += times.get(problem.target_a, 0) - times.get(problem.target_b, 0)
    return total


def oracle_bounds(problem):
    values = []
    for instants_per_thread, phases in _candidates(problem):
        total = _score(problem, instants_per_thread, phases)
        if total is not None:
            values.append(total)
    if not values:
        return None
    return min(values), max(values)
