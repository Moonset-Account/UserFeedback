"""Exact external merge scheduler.

Model
-----
* A tape is a FIFO of sorted runs.  A run occupies an absolute position on the
  tape (its "slot"); the read head always sits at the next unconsumed run.
* A *merge step* reads the head run of at least two distinct readable tapes and
  appends one merged run to the current output tape.
* The output tape must be empty when it is loaded.  It may then receive many
  merge groups back to back ("同一输出带可连续接收合成段").  Changing the output
  tape forces a reload, which starts a new *pass*.
* A tape that still holds unread input cannot become the output: every pass
  starts on a tape with no remaining runs, and only the loaded output tape is
  written during that pass.
* If one run remains it already is the answer; no final consolidation copy is
  made.  (``no final copy`` is why a final copy never helps: it would only add
  bytes, and the result tape is simply the tape holding that run.)
* Objective, lexicographic: total copied bytes, then number of output loads
  (= number of passes).

Why the search is exact for the stated limits
---------------------------------------------
Each state records, for every tape, the ordered sizes/records of its remaining
runs and the currently loaded output tape.  Every legal step consumes >= 2 runs
and produces exactly 1, so the run count strictly decreases and the tree has
depth <= initial_runs - 1 (<= 7 for 8 runs).  A dominance memo keyed by
(per-tape size vectors, loaded tape) discards prefixes that are no worse in both
objectives, and the lower bound ``sum(remaining sizes)`` is admissible whenever
more than one run remains: with >= 2 runs every byte must be copied at least
once before a single run can be left.  Passes contribute a second admissible
bound (at least one load when no output is loaded).  All costs are
non-negative, so the branch-and-bound returns the lexicographic optimum.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Iterable, Sequence

from .model import (
    NO_EMPTY_TAPE,
    NO_PLAN,
    OK,
    CatalogEntry,
    Evaluation,
    Infeasibility,
    MergeGroup,
    Pass,
    Plan,
    PlanError,
    Record,
    Segment,
    Step,
    TapeSpec,
    stable_merge,
    validate_segments,
    validate_tape_specs,
)


# ---------------------------------------------------------------------------
# Internal run representation


@dataclass(frozen=True)
class _Run:
    uid: str
    records: tuple[Record, ...]
    rec_bytes: tuple[int, ...]

    @property
    def size(self) -> int:
        return sum(self.rec_bytes)

    @property
    def count(self) -> int:
        return len(self.records)


def allocate_bytes(size: int, count: int) -> tuple[int, ...]:
    """Distribute ``size`` bytes over ``count`` records deterministically.

    The first ``size % count`` records get one extra byte.  The sum is exactly
    ``size``.  Replay uses the same function, so plans and replay agree.
    """
    if count == 0:
        if size:
            raise PlanError("a segment with bytes must contain at least one record")
        return ()
    if size < 0:
        raise PlanError("negative segment size")
    base, rem = divmod(size, count)
    return tuple(base + 1 if i < rem else base for i in range(count))


def run_from_segment(seg: Segment) -> _Run:
    if not seg.records:
        raise PlanError("segment %r has no records" % (seg.uid,))
    return _Run(seg.uid, tuple(seg.records), allocate_bytes(seg.size, len(seg.records)))


def _merge_runs(runs: Sequence[_Run], uid: str) -> _Run:
    merged = stable_merge([run.records for run in runs])
    byte_of = {rec.seq: b for run in runs for rec, b in zip(run.records, run.rec_bytes)}
    return _Run(uid, merged, tuple(byte_of[rec.seq] for rec in merged))


# ---------------------------------------------------------------------------
# State


@dataclass(frozen=True)
class _State:
    tapes: tuple[tuple[_Run, ...], ...]
    bases: tuple[int, ...]   # number of runs already consumed from each tape
    loaded: int | None       # output tape currently loaded, if any

    def run_count(self) -> int:
        return sum(len(runs) for runs in self.tapes)

    def remaining_bytes(self) -> int:
        return sum(run.size for runs in self.tapes for run in runs)

    def size_signature(self) -> tuple:
        return tuple(tuple(run.size for run in runs) for runs in self.tapes)


@dataclass(frozen=True)
class _Action:
    output_tape: int
    output_position: int
    input_tapes: tuple[int, ...]
    input_positions: tuple[int, ...]
    input_uids: tuple[str, ...]
    new_run: _Run
    loaded_now: bool  # this action started a new pass (one load)

    @property
    def copied_bytes(self) -> int:
        return self.new_run.size


@dataclass(frozen=True)
class _Best:
    evaluation: Evaluation
    steps: int
    actions: tuple[_Action, ...]


def _state_signature(state: _State) -> tuple:
    return (state.size_signature(), state.loaded)


class _Solver:
    def __init__(self, specs: Sequence[TapeSpec], start: _State):
        self.specs = specs
        self.readable = [s.readable for s in specs]
        self.writable = [s.writable for s in specs]
        self.start = start
        self.best: _Best | None = None
        self.memo: dict[tuple, tuple[int, int]] = {}
        self.nodes = 0

    # -- objective --------------------------------------------------------
    def _is_better(self, evaluation: Evaluation, steps: int) -> bool:
        if self.best is None:
            return True
        return (evaluation.copy_bytes, evaluation.load_count, steps) < (
            self.best.evaluation.copy_bytes,
            self.best.evaluation.load_count,
            self.best.steps,
        )

    def solve(self) -> _Best | None:
        if self.start.run_count() <= 1:
            return _Best(Evaluation(0, 0), 0, ())
        self._dfs(self.start, Evaluation(0, 0), (), 0)
        return self.best

    # -- moves ------------------------------------------------------------
    def _merge_moves(self, state: _State, depth: int, output: int, loaded_now: bool):
        input_tapes = [
            t for t in range(len(self.specs))
            if t != output and self.readable[t] and state.tapes[t]
        ]
        for k in range(2, len(input_tapes) + 1):
            for combo in itertools.combinations(input_tapes, k):
                runs = [state.tapes[t][0] for t in combo]
                uid = "s%d" % depth
                new_run = _merge_runs(runs, uid)
                yield _Action(
                    output_tape=output,
                    output_position=state.bases[output] + len(state.tapes[output]),
                    input_tapes=combo,
                    input_positions=tuple(state.bases[t] for t in combo),
                    input_uids=tuple(run.uid for run in runs),
                    new_run=new_run,
                    loaded_now=loaded_now,
                )

    def _moves(self, state: _State, depth: int) -> list[_Action]:
        moves: list[_Action] = []
        if state.loaded is not None:
            moves.extend(self._merge_moves(state, depth, state.loaded, False))
        empties = [
            t for t in range(len(self.specs))
            if self.writable[t] and t != state.loaded and not state.tapes[t]
        ]
        for output in empties:
            moves.extend(self._merge_moves(state, depth, output, True))
        # Deterministic exploration order; the objective itself is unaffected.
        moves.sort(key=lambda a: (
            a.loaded_now, a.copied_bytes, a.output_tape, a.input_tapes, a.new_run.uid
        ))
        return moves

    @staticmethod
    def _apply(state: _State, action: _Action) -> _State:
        tapes = list(state.tapes)
        bases = list(state.bases)
        for tape in action.input_tapes:
            tapes[tape] = tapes[tape][1:]
            bases[tape] += 1
        tapes[action.output_tape] = tapes[action.output_tape] + (action.new_run,)
        loaded = action.output_tape
        return _State(tuple(tapes), tuple(bases), loaded)

    # -- search -----------------------------------------------------------
    def _dfs(
        self, state: _State, cost: Evaluation, actions: tuple[_Action, ...], depth: int
    ) -> None:
        self.nodes += 1
        remaining = state.run_count()
        if remaining == 1:
            if self._is_better(cost, len(actions)):
                self.best = _Best(cost, len(actions), actions)
            return
        if remaining == 0:  # pragma: no cover - unreachable by construction
            return

        # Admissible lower bound on still-needed copied bytes.  With more than
        # one run left, every run is copied at least once except the single
        # run that may survive untouched as the final result; the largest run
        # is the most generous such exemption, so this bound never
        # over-estimates the true remaining cost.
        sizes = [run.size for runs in state.tapes for run in runs]
        byte_lb = sum(sizes) - max(sizes)
        total_lb = cost.copy_bytes + byte_lb
        load_lb = cost.load_count + (0 if state.loaded is not None else 1)
        if self.best is not None:
            bound = (total_lb, load_lb, len(actions))
            best_key = (
                self.best.evaluation.copy_bytes,
                self.best.evaluation.load_count,
                self.best.steps,
            )
            if bound >= best_key:
                return

        key = _state_signature(state)
        previous = self.memo.get(key)
        if previous is not None and previous <= (cost.copy_bytes, cost.load_count):
            return
        self.memo[key] = (cost.copy_bytes, cost.load_count)

        for action in self._moves(state, depth):
            next_cost = Evaluation(
                cost.copy_bytes + action.copied_bytes,
                cost.load_count + (1 if action.loaded_now else 0),
            )
            self._dfs(self._apply(state, action), next_cost, actions + (action,), depth + 1)


# ---------------------------------------------------------------------------
# Plan construction


def _catalog(state: _State) -> tuple[CatalogEntry, ...]:
    entries: list[CatalogEntry] = []
    for tape, runs in enumerate(state.tapes):
        for offset, run in enumerate(runs):
            entries.append(
                CatalogEntry(
                    tape=tape,
                    position=state.bases[tape] + offset,
                    uid=run.uid,
                    size=run.size,
                    count=run.count,
                    first_key=run.records[0].key if run.records else None,
                    last_key=run.records[-1].key if run.records else None,
                )
            )
    return tuple(entries)


def _build_plan(
    specs: Sequence[TapeSpec],
    segments: Sequence[Segment],
    start: _State,
    best: _Best,
    result: str,
    detail: str,
    infeasibility: Infeasibility | None = None,
) -> Plan:
    state = start
    steps: list[Step] = []
    groups_by_pass: list[list[MergeGroup]] = []
    step_ids_by_pass: list[list[int]] = []
    pass_outputs: list[int] = []
    pass_index = -1

    for index, action in enumerate(best.actions):
        if action.loaded_now:
            pass_index += 1
            groups_by_pass.append([])
            step_ids_by_pass.append([])
            pass_outputs.append(action.output_tape)
        state = _Solver._apply(state, action)
        step = Step(
            index=index,
            pass_index=pass_index,
            output_tape=action.output_tape,
            output_position=action.output_position,
            output_uid=action.new_run.uid,
            output_size=action.new_run.size,
            inputs=tuple(
                (t, pos, uid)
                for t, pos, uid in zip(
                    action.input_tapes, action.input_positions, action.input_uids
                )
            ),
            catalog_after=_catalog(state),
            loaded_now=action.loaded_now,
        )
        steps.append(step)
        step_ids_by_pass[pass_index].append(index)
        groups_by_pass[pass_index].append(
            MergeGroup(
                segments=tuple((t, pos) for t, pos, _ in step.inputs),
                segment_uids=tuple(uid for _, _, uid in step.inputs),
                output_tape=action.output_tape,
                output_position=action.output_position,
                output_uid=action.new_run.uid,
                output_size=action.new_run.size,
            )
        )

    passes = tuple(
        Pass(
            index=i,
            output_tape=pass_outputs[i],
            steps=tuple(step_ids_by_pass[i]),
            groups=tuple(groups_by_pass[i]),
            load_tape=pass_outputs[i],
        )
        for i in range(len(pass_outputs))
    )

    if state.run_count() == 1:
        result_tape = next(t for t, runs in enumerate(state.tapes) if runs)
        result_records = state.tapes[result_tape][0].records
    else:  # 0 runs is impossible; >1 only for an infeasible plan
        result_tape = None
        result_records = ()

    return Plan(
        tape_count=len(specs),
        readable=tuple(t for t, spec in enumerate(specs) if spec.readable),
        read_only=tuple(t for t, spec in enumerate(specs) if spec.read_only),
        input_segments=tuple(segments),
        steps=tuple(steps),
        passes=passes,
        final_catalog=_catalog(state),
        result_tape=result_tape,
        result_records=result_records,
        evaluation=best.evaluation,
        result=result,
        detail=detail,
        infeasibility=infeasibility,
    )


# ---------------------------------------------------------------------------
# Public entry point


def _initial_state(specs: Sequence[TapeSpec], segments: Sequence[Segment]) -> _State:
    by_tape: list[list[Segment]] = [[] for _ in specs]
    for seg in segments:
        by_tape[seg.tape].append(seg)
    tapes: list[tuple[_Run, ...]] = []
    for segs in by_tape:
        segs.sort(key=lambda s: s.position)
        tapes.append(tuple(run_from_segment(seg) for seg in segs))
    return _State(tuple(tapes), tuple(0 for _ in specs), None)


def _infeasibility(
    specs: Sequence[TapeSpec],
    start: _State,
    kind: str,
    detail: str,
) -> Infeasibility:
    empty_tapes = tuple(t for t, runs in enumerate(start.tapes) if not runs)
    empty_writable = tuple(
        t for t in empty_tapes if specs[t].writable
    )
    return Infeasibility(
        kind=kind,
        detail=detail,
        empty_tape=empty_tapes,
        empty_writable=empty_writable,
    )


def plan_merge(
    segments: Sequence[Segment],
    tape_count: int = 4,
    read_only: Iterable[int] = (),
) -> Plan:
    """Plan an optimal merge of already-sorted runs.

    ``read_only`` lists tapes that may only be read.  Every other tape is
    read-write.  Tapes without runs are valid output candidates when they are
    writable.  At most 4 tapes / 8 runs are the stated operating limits; larger
    inputs work but the exact search grows quickly.
    """
    if not isinstance(tape_count, int) or isinstance(tape_count, bool) or tape_count <= 0:
        raise PlanError("tape_count must be a positive int")
    if tape_count > 4:
        raise PlanError("at most 4 tapes are supported (got %d)" % tape_count)
    segments = tuple(segments)
    read_only = tuple(read_only)
    bad_read_only = [
        t for t in read_only
        if not isinstance(t, int) or isinstance(t, bool) or not 0 <= t < tape_count
    ]
    if bad_read_only:
        raise PlanError("read_only tape ids out of range: %r" % (bad_read_only,))

    specs = [TapeSpec(tape=t, readable=True, read_only=(t in set(read_only)))
             for t in range(tape_count)]
    validate_tape_specs(specs, tape_count)
    validate_segments(segments, tape_count)
    if len(segments) > 8:
        raise PlanError("at most 8 input runs are supported (got %d)" % len(segments))

    start = _initial_state(specs, segments)
    total = start.run_count()

    if total == 0:  # pragma: no cover - validate_segments rejects this
        raise PlanError("no input segments")
    if total == 1:
        run_tape = next(t for t, runs in enumerate(start.tapes) if runs)
        best = _Best(Evaluation(0, 0), 0, ())
        return _build_plan(
            specs, segments, start, best, OK,
            "single run already on tape %d; it is the result tape, no copy made"
            % run_tape,
        )

    empty_tapes = [t for t, runs in enumerate(start.tapes) if not runs]
    if not empty_tapes:
        infeasible = _infeasibility(
            specs, start, NO_EMPTY_TAPE,
            "every tape holds at least one run; no tape can be loaded as output",
        )
        best = _Best(Evaluation(0, 0), 0, ())
        return _build_plan(
            specs, segments, start, best, NO_EMPTY_TAPE, infeasible.detail,
            infeasibility=infeasible,
        )

    empty_writable = [t for t in empty_tapes if specs[t].writable]
    if not empty_writable:
        infeasible = _infeasibility(
            specs, start, NO_PLAN,
            "empty tapes exist but all are read-only; no output tape can be used",
        )
        best = _Best(Evaluation(0, 0), 0, ())
        return _build_plan(
            specs, segments, start, best, NO_PLAN, infeasible.detail,
            infeasibility=infeasible,
        )

    readable_with_runs = [
        t for t, runs in enumerate(start.tapes) if runs and specs[t].readable
    ]
    if len(readable_with_runs) < 2:
        infeasible = _infeasibility(
            specs, start, NO_PLAN,
            "fewer than two readable tapes hold runs; a merge needs two input tapes",
        )
        best = _Best(Evaluation(0, 0), 0, ())
        return _build_plan(
            specs, segments, start, best, NO_PLAN, infeasible.detail,
            infeasibility=infeasible,
        )

    solver = _Solver(specs, start)
    best = solver.solve()
    if best is None:
        infeasible = _infeasibility(
            specs, start, NO_PLAN,
            "an empty tape exists, but no sequence of legal merges reduces the "
            "machine to a single run (tape capabilities / read-only layout)",
        )
        return _build_plan(
            specs, segments, start, _Best(Evaluation(0, 0), 0, ()), NO_PLAN,
            infeasible.detail, infeasibility=infeasible,
        )
    return _build_plan(
        specs, segments, start, best, OK,
        "optimal plan: %d copied bytes, %d output load(s), %d merge step(s)"
        % (best.evaluation.copy_bytes, best.evaluation.load_count, best.steps),
    )


def plan_tapes(
    tapes: Sequence[Sequence[Sequence[tuple]]],
    tape_count: int | None = None,
    read_only: Iterable[int] = (),
) -> Plan:
    """Convenience wrapper.

    ``tapes[t]`` is a list of segments on tape ``t``; each segment is a list of
    ``(key, seq)`` pairs.  Segment size defaults to its record count.  Segment
    order on the tape is list order.
    """
    made: list[Segment] = []
    for tape, segs in enumerate(tapes):
        for position, recs in enumerate(segs):
            records = tuple(Record(key=k, seq=s) for k, s in recs)
            made.append(
                Segment(
                    tape=tape,
                    position=position,
                    size=len(records),
                    records=records,
                )
            )
    return plan_merge(
        made,
        tape_count=len(tapes) if tape_count is None else tape_count,
        read_only=read_only,
    )
