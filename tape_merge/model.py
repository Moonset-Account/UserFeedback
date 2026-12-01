"""Core data model for the external tape-merge planner.

Terminology
-----------
tape      A sequential read/write device.  A tape is ``readable`` when the
          problem statement says it may be READ.  A tape that is not
          read-only may be WRITTEN, but being writable does not by itself
          grant read permission.
segment   A maximal already-sorted run living on one tape.  Runs are addressed
          by ``(tape, position)`` where ``position`` is the 0-based order of
          the run on that tape at the moment it is observed.
record    A single key with its original input sequence number.  The sequence
          number is unique and is the stable tie-breaker for equal keys.

This module contains only data and validation.  Planning lives in
``tape_merge.planner``; crash-safe replay lives in ``tape_merge.replay``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

# Result kinds (constants, never ad-hoc strings, so typos fail loudly).
OK = "ok"
NO_EMPTY_TAPE = "no_empty_tape"  # 全机没有空带: 没有任何带处于空状态
NO_PLAN = "no_plan"              # 存在空带, 但无法完成归并 (含全只读/可读不足)


class PlanError(ValueError):
    """Raised when the caller supplies an input that violates the contract."""


def _is_nonneg_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


@dataclass(frozen=True)
class Record:
    """One record: a sort key plus the row number it had in the input."""

    key: object
    seq: int

    def __post_init__(self) -> None:
        if not isinstance(self.seq, int) or isinstance(self.seq, bool):
            raise PlanError("record seq must be int, got %r" % (self.seq,))
        if isinstance(self.key, (list, dict, set, bytearray)):
            raise PlanError("record key must be a scalar such as int or str")
        try:
            hash(self.key)
        except TypeError as exc:  # pragma: no cover - defensive
            raise PlanError("record key must be hashable") from exc

    def as_dict(self) -> dict:
        return {"key": self.key, "seq": self.seq}


@dataclass(frozen=True)
class Segment:
    """One already-sorted run.

    ``size`` is the byte count used by the cost model (段字节数).  ``records``
    is the ordered record payload; planning needs it to return the final order
    and replay needs it to rebuild streams.  ``uid`` is a stable label used in
    catalogs; for input runs it defaults to ``t<tape>p<position>``.
    """

    tape: int
    position: int
    size: int
    records: tuple[Record, ...] = field(default_factory=tuple)
    uid: str = ""
    first_key: object = None
    last_key: object = None

    def __post_init__(self) -> None:
        if not _is_nonneg_int(self.tape) or not _is_nonneg_int(self.position):
            raise PlanError("segment tape/position must be non-negative ints")
        if not _is_nonneg_int(self.size):
            raise PlanError("segment size must be a non-negative int")
        object.__setattr__(self, "records", tuple(self.records))
        if not self.uid:
            object.__setattr__(self, "uid", "t%dp%d" % (self.tape, self.position))
        if self.records:
            object.__setattr__(self, "first_key", self.records[0].key)
            object.__setattr__(self, "last_key", self.records[-1].key)

    @property
    def ref(self) -> tuple[int, int]:
        return (self.tape, self.position)

    @property
    def count(self) -> int:
        return len(self.records)

    def key_order(self) -> tuple:
        return tuple((r.key, r.seq) for r in self.records)

    def as_dict(self) -> dict:
        return {
            "tape": self.tape,
            "position": self.position,
            "size": self.size,
            "uid": self.uid,
            "count": len(self.records),
            "first_key": self.first_key,
            "last_key": self.last_key,
        }


@dataclass(frozen=True)
class TapeSpec:
    """Read/write capability of one tape."""

    tape: int
    readable: bool
    read_only: bool

    def __post_init__(self) -> None:
        if not _is_nonneg_int(self.tape):
            raise PlanError("tape id must be a non-negative int")
        if self.read_only and not self.readable:
            # "read-only" means read-but-not-write; it is still a reader.
            object.__setattr__(self, "readable", True)

    @property
    def writable(self) -> bool:
        return not self.read_only


@dataclass(frozen=True)
class MergeGroup:
    """The runs consumed by one merge step, in the order they were read."""

    segments: tuple[tuple[int, int], ...]
    segment_uids: tuple[str, ...]
    output_tape: int
    output_position: int
    output_uid: str
    output_size: int


@dataclass(frozen=True)
class CatalogEntry:
    tape: int
    position: int
    uid: str
    size: int
    count: int
    first_key: object
    last_key: object

    def as_dict(self) -> dict:
        return {
            "tape": self.tape,
            "position": self.position,
            "uid": self.uid,
            "size": self.size,
            "count": self.count,
            "first_key": self.first_key,
            "last_key": self.last_key,
        }


@dataclass(frozen=True)
class Step:
    """One merge: >=2 input tapes, one head run each, one empty/loaded output."""

    index: int
    pass_index: int
    output_tape: int
    output_position: int
    output_uid: str
    output_size: int
    inputs: tuple[tuple[int, int, str], ...]  # tape, current position, uid
    catalog_after: tuple[CatalogEntry, ...]
    loaded_now: bool  # did this step (re)load the output tape?

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "pass": self.pass_index,
            "output_tape": self.output_tape,
            "output_position": self.output_position,
            "output_uid": self.output_uid,
            "output_size": self.output_size,
            "loaded_now": self.loaded_now,
            "inputs": [list(item) for item in self.inputs],
            "catalog_after": [entry.as_dict() for entry in self.catalog_after],
        }


@dataclass(frozen=True)
class Pass:
    """A maximal run of steps writing to the same loaded output tape."""

    index: int
    output_tape: int
    steps: tuple[int, ...]
    groups: tuple[MergeGroup, ...]
    load_tape: int | None

    @property
    def copy_bytes(self) -> int:
        return sum(g.output_size for g in self.groups)

    @property
    def load_count(self) -> int:
        return 0 if self.load_tape is None else 1


@dataclass(frozen=True)
class Evaluation:
    """Lexicographic score: (copied bytes, load count)."""

    copy_bytes: int
    load_count: int

    def __iter__(self):
        yield self.copy_bytes
        yield self.load_count

    def as_tuple(self) -> tuple[int, int]:
        return (self.copy_bytes, self.load_count)


@dataclass(frozen=True)
class Infeasibility:
    kind: str
    detail: str
    empty_tape: tuple[int, ...] = ()
    empty_writable: tuple[int, ...] = ()

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "detail": self.detail,
            "empty_tape": list(self.empty_tape),
            "empty_writable": list(self.empty_writable),
        }


@dataclass(frozen=True)
class Plan:
    tape_count: int
    readable: tuple[int, ...]
    read_only: tuple[int, ...]
    input_segments: tuple[Segment, ...]
    steps: tuple[Step, ...]
    passes: tuple[Pass, ...]
    final_catalog: tuple[CatalogEntry, ...]
    result_tape: int | None
    result_records: tuple[Record, ...]
    evaluation: Evaluation
    result: str
    detail: str
    infeasibility: Infeasibility | None = None

    @property
    def copy_bytes(self) -> int:
        return self.evaluation.copy_bytes

    @property
    def load_count(self) -> int:
        return self.evaluation.load_count

    @property
    def step_count(self) -> int:
        return len(self.steps)

    @property
    def initial_segment_count(self) -> int:
        return len(self.input_segments)

    @property
    def final_segment_count(self) -> int:
        return len(self.final_catalog)

    @property
    def feasible(self) -> bool:
        return self.result == OK

    def as_dict(self) -> dict:
        return {
            "result": self.result,
            "detail": self.detail,
            "tapes": self.tape_count,
            "readable": list(self.readable),
            "read_only": list(self.read_only),
            "result_tape": self.result_tape,
            "initial_segments": self.initial_segment_count,
            "final_segments": self.final_segment_count,
            "copy_bytes": self.copy_bytes,
            "load_count": self.load_count,
            "steps": self.step_count,
            "infeasibility": None if self.infeasibility is None else self.infeasibility.as_dict(),
            "input_segments": [s.as_dict() for s in self.input_segments],
            "step_details": [s.as_dict() for s in self.steps],
            "passes": [
                {
                    "index": p.index,
                    "output_tape": p.output_tape,
                    "load_tape": p.load_tape,
                    "load_bytes": p.copy_bytes,
                    "steps": list(p.steps),
                    "groups": [
                        {
                            "inputs": [list(ref) for ref in g.segments],
                            "input_uids": list(g.segment_uids),
                            "output": [g.output_tape, g.output_position],
                            "output_uid": g.output_uid,
                            "bytes": g.output_size,
                        }
                        for g in p.groups
                    ],
                }
                for p in self.passes
            ],
            "final_catalog": [c.as_dict() for c in self.final_catalog],
            "result_order": [r.as_dict() for r in self.result_records],
        }


# ---------------------------------------------------------------------------
# Validation / normalisation helpers

def normalize_tape_specs(
    readable: Iterable[int], read_only: Iterable[int], tape_count: int
) -> list[TapeSpec]:
    if not isinstance(tape_count, int) or tape_count <= 0:
        raise PlanError("tape_count must be a positive int")
    readable_set = {int(t) for t in readable}
    read_only_set = {int(t) for t in read_only}
    bad = [t for t in readable_set | read_only_set if not 0 <= t < tape_count]
    if bad:
        raise PlanError("tape ids out of range: %r" % (sorted(bad),))
    specs: list[TapeSpec] = []
    for t in range(tape_count):
        ro = t in read_only_set
        specs.append(TapeSpec(tape=t, readable=(t in readable_set) or ro, read_only=ro))
    return specs


def validate_tape_specs(
    specs: Iterable[TapeSpec], tape_count: int
) -> dict[int, TapeSpec]:
    by_tape: dict[int, TapeSpec] = {}
    for spec in specs:
        if not 0 <= spec.tape < tape_count:
            raise PlanError("tape %d out of range 0..%d" % (spec.tape, tape_count - 1))
        if spec.tape in by_tape:
            raise PlanError("duplicate tape spec for tape %d" % spec.tape)
        by_tape[spec.tape] = spec
    for t in range(tape_count):
        by_tape.setdefault(t, TapeSpec(tape=t, readable=False, read_only=False))
    return by_tape


def validate_segments(segments: Sequence[Segment], tape_count: int) -> None:
    if not segments:
        raise PlanError("at least one input segment is required")
    seen_ref: set[tuple[int, int]] = set()
    seen_seq: set[int] = set()
    positions: dict[int, set[int]] = {}
    key_type: type | None = None
    for seg in segments:
        if not 0 <= seg.tape < tape_count:
            raise PlanError("segment tape %d out of range" % seg.tape)
        if seg.ref in seen_ref:
            raise PlanError("duplicate segment at %r" % (seg.ref,))
        seen_ref.add(seg.ref)
        positions.setdefault(seg.tape, set()).add(seg.position)
        prev: tuple | None = None
        for rec in seg.records:
            if rec.seq in seen_seq:
                raise PlanError("duplicate record seq %d (each record must be unique)"
                                % rec.seq)
            seen_seq.add(rec.seq)
            if key_type is None:
                key_type = type(rec.key)
            elif type(rec.key) is not key_type:
                raise PlanError("all record keys must share one comparable type")
            cur = (rec.key, rec.seq)
            if prev is not None and cur < prev:
                raise PlanError("segment %r is not sorted by (key, seq)" % (seg.uid,))
            prev = cur
    for tape, pos in positions.items():
        if pos != set(range(len(pos))):
            raise PlanError("segment positions on tape %d must be 0..n-1" % tape)


def check_readable_segments(
    segments: Sequence[Segment], specs: Mapping[int, TapeSpec]
) -> None:
    for seg in segments:
        spec = specs.get(seg.tape)
        if spec is None or not spec.readable:
            raise PlanError("tape %d holds segments but is not marked readable"
                            % seg.tape)


def stable_merge(streams: Sequence[Sequence[Record]]) -> tuple[Record, ...]:
    """K-way stable merge; ties on equal keys go to the smaller original seq."""
    import heapq

    heap: list[tuple[object, int, int, int]] = []
    for si, stream in enumerate(streams):
        if stream:
            rec = stream[0]
            heap.append((rec.key, rec.seq, si, 0))
    heapq.heapify(heap)
    out: list[Record] = []
    while heap:
        key, seq, si, pos = heapq.heappop(heap)
        out.append(streams[si][pos])
        pos += 1
        if pos < len(streams[si]):
            rec = streams[si][pos]
            heapq.heappush(heap, (rec.key, rec.seq, si, pos))
    return tuple(out)
