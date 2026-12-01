"""Independent checker and brute-force optimum for merge plans.

``validate_plan`` re-simulates a plan from its input runs using a deliberately
different code path from the solver (explicit per-tape run lists, explicit
head-of-tape checks) and asserts every rule of the problem statement.

``brute_force_best`` performs an exhaustive, unpruned search over every legal
schedule for small inputs.  It is intentionally naive; its only job is to give
an independent optimum that ``tests/test_planner.py`` compares against the
solver on randomised cases.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Iterable, Sequence

from .model import OK, Record, Segment, stable_merge
from .planner import Plan


class VerificationError(AssertionError):
    pass


def validate_plan(plan: Plan) -> None:
    """Raise :class:`VerificationError` if the plan breaks any stated rule."""
    if plan.result != OK:
        if plan.steps or plan.result_tape is not None:
            raise VerificationError("infeasible plan must not carry steps/result tape")
        return

    n_tapes = plan.tape_count
    writable = {t for t in range(n_tapes) if t not in set(plan.read_only)}
    readable = set(plan.readable)

    # (uid, records, size) per tape, in tape order.
    tapes: list[list[tuple[str, tuple[Record, ...], int]]] = [[] for _ in range(n_tapes)]
    for seg in sorted(plan.input_segments, key=lambda s: (s.tape, s.position)):
        tapes[seg.tape].append((seg.uid, tuple(seg.records), seg.size))
        if seg.tape not in readable:
            raise VerificationError("input tape %d is not readable" % seg.tape)

    total_bytes = 0
    loads = 0
    loaded: int | None = None
    pass_index = -1
    last_output_position: dict[int, int] = {}
    produced_this_pass: dict[int, list[str]] = {}

    for step in plan.steps:
        if step.output_tape not in writable:
            raise VerificationError("step %d writes to non-writable tape %d"
                                    % (step.index, step.output_tape))
        if len(step.inputs) < 2:
            raise VerificationError("step %d has fewer than 2 inputs" % step.index)
        in_tapes = [t for t, _p, _u in step.inputs]
        if len(set(in_tapes)) != len(in_tapes):
            raise VerificationError("step %d reads one tape twice" % step.index)
        if step.output_tape in in_tapes:
            raise VerificationError("step %d reads and writes the same tape" % step.index)
        for t in in_tapes:
            if t not in readable:
                raise VerificationError("step %d reads non-readable tape %d"
                                        % (step.index, t))

        loaded_now = step.output_tape != loaded
        if loaded_now != step.loaded_now:
            raise VerificationError("step %d load flag mismatch" % step.index)
        if loaded_now:
            if tapes[step.output_tape]:
                raise VerificationError(
                    "step %d loads non-empty output tape %d (holds %d run(s))"
                    % (step.index, step.output_tape, len(tapes[step.output_tape])))
            loads += 1
            pass_index += 1
            loaded = step.output_tape
            produced_this_pass[step.output_tape] = []
        else:
            if step.output_tape != loaded:
                raise VerificationError("step %d continues on an unloaded tape" % step.index)
            if [uid for uid, _r, _s in tapes[step.output_tape]] != produced_this_pass[step.output_tape]:
                raise VerificationError(
                    "step %d continues a tape that holds runs from another pass"
                    % step.index)
        if step.pass_index != pass_index:
            raise VerificationError("step %d pass index mismatch" % step.index)

        streams: list[tuple[Record, ...]] = []
        for tape, _pos, uid in step.inputs:
            if not tapes[tape]:
                raise VerificationError("step %d reads empty tape %d" % (step.index, tape))
            head_uid, head_records, _head_size = tapes[tape][0]
            if uid != head_uid:
                raise VerificationError(
                    "step %d reads %r from tape %d but head is %r"
                    % (step.index, uid, tape, head_uid))
            streams.append(head_records)

        merged = stable_merge(streams)
        expected_bytes = sum(tapes[t][0][2] for t in in_tapes)
        if step.output_size != expected_bytes:
            raise VerificationError("step %d output size %d != %d"
                                    % (step.index, step.output_size, expected_bytes))
        if list(merged) != sorted(merged, key=lambda r: (r.key, r.seq)):
            raise VerificationError("step %d output is not sorted" % step.index)
        if sorted(r.seq for r in merged) != sorted(r.seq for s in streams for r in s):
            raise VerificationError("step %d dropped or duplicated records" % step.index)

        for tape in in_tapes:
            tapes[tape].pop(0)
        tapes[step.output_tape].append((step.output_uid, merged, expected_bytes))
        produced_this_pass[step.output_tape].append(step.output_uid)
        total_bytes += expected_bytes

        if step.catalog_after:
            actual = [(c.tape, c.uid, c.size) for c in step.catalog_after]
            expected = [
                (t, uid, size) for t in range(n_tapes)
                for (uid, _recs, size) in tapes[t]
            ]
            if actual != expected:
                raise VerificationError("step %d catalog mismatch" % step.index)

    if total_bytes != plan.copy_bytes:
        raise VerificationError("copy bytes %d != %d" % (plan.copy_bytes, total_bytes))
    if loads != plan.load_count:
        raise VerificationError("load count %d != %d" % (plan.load_count, loads))

    remaining = [(t, item) for t in range(n_tapes) for item in tapes[t]]
    if len(remaining) != 1:
        raise VerificationError("plan ends with %d runs, expected 1" % len(remaining))
    tape, (_uid, records, _size) = remaining[0]
    if plan.result_tape != tape:
        raise VerificationError("result tape %r != %r" % (plan.result_tape, tape))
    if list(plan.result_records) != list(records):
        raise VerificationError("result order differs from the surviving run")
    if plan.final_catalog and len(plan.final_catalog) != 1:
        raise VerificationError("final catalog must hold exactly one run")


# ---------------------------------------------------------------------------
# Brute force


@dataclass(frozen=True)
class _BState:
    tapes: tuple[tuple[tuple[tuple[Record, ...], int], ...], ...]
    loaded: int | None

    def runs(self) -> int:
        return sum(len(t) for t in self.tapes)


def brute_force_best(
    segments: Sequence[Segment],
    tape_count: int,
    read_only: Iterable[int] = (),
) -> tuple[int, int] | None:
    """Exhaustively return the optimal ``(copied bytes, loads)`` or ``None``."""
    read_only = set(read_only)
    writable = [t not in read_only for t in range(tape_count)]
    by_tape: list[list[Segment]] = [[] for _ in range(tape_count)]
    for seg in segments:
        by_tape[seg.tape].append(seg)
    start = _BState(
        tuple(
            tuple((tuple(s.records), s.size) for s in sorted(runs, key=lambda s: s.position))
            for runs in by_tape
        ),
        None,
    )
    best: tuple[int, int] | None = None
    seen: set[tuple] = set()

    def rec(state: _BState, cost: tuple[int, int]) -> None:
        nonlocal best
        if best is not None and cost >= best:
            return
        if state.runs() <= 1:
            if best is None or cost < best:
                best = cost
            return
        sig = (
            tuple(tuple(tuple(r.seq for r in run) for run, _s in runs) for runs in state.tapes),
            state.loaded,
            cost,
        )
        if sig in seen:
            return
        seen.add(sig)

        outputs: list[tuple[int, bool]] = []
        if state.loaded is not None:
            outputs.append((state.loaded, False))
        for t in range(tape_count):
            if writable[t] and t != state.loaded and not state.tapes[t]:
                outputs.append((t, True))
        for out, is_load in outputs:
            sources = [t for t in range(tape_count) if t != out and state.tapes[t]]
            for k in range(2, len(sources) + 1):
                for combo in itertools.combinations(sources, k):
                    streams = [state.tapes[t][0][0] for t in combo]
                    merged = stable_merge(streams)
                    added = sum(state.tapes[t][0][1] for t in combo)
                    tapes = list(state.tapes)
                    for t in combo:
                        tapes[t] = tapes[t][1:]
                    tapes[out] = tapes[out] + ((merged, added),)
                    rec(
                        _BState(tuple(tapes), out),
                        (cost[0] + added, cost[1] + (1 if is_load else 0)),
                    )

    rec(start, (0, 0))
    return best
