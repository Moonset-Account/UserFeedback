"""Crash-safe replay of a merge plan.

Durability model
----------------
A plan is a sequence of merge steps.  Step ``i`` reads whole runs from its
input tapes and produces one run ``stepNN_<uid>.bin``.  Each output file is
written record by record, with three phases per record:

1. **WRITE**   append the encoded record at the current output offset.
2. **FENCE**   fsync the output file; its length becomes the authoritative
   durable prefix.
3. **CONFIRM** atomically replace ``journal.json`` with the new cursors: the
   number of records consumed from every input run plus the durable output
   length.

A power loss can land

* during a WRITE (a *torn* trailing record may exist),
* after FENCE but before CONFIRM (bytes are durable, journal lags behind),
* after CONFIRM (fully committed).

Recovery is idempotent:

* a durable record that matches the expected continuation is **adopted**
  instead of rewritten (fence-before-confirm case);
* an incomplete or mismatching tail is truncated back to the last matching
  record boundary;
* writing resumes exactly after the confirmed/adopted prefix, driven by the
  per-input record cursors.

A record that is already durable is therefore never written twice, so the
final output cannot contain a duplicated ``seq``.  ``FaultySink`` and the
``crash_*`` arguments inject every one of those failure points; tests sweep
them across all writes.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .model import Plan, Record
from .planner import _Run, _merge_runs, allocate_bytes


class ReplayError(RuntimeError):
    """The journal/output state on disk is inconsistent with the plan."""


class CrashInjected(RuntimeError):
    """Raised by the fault injector to simulate a power loss."""


# ---------------------------------------------------------------------------
# Durable helpers


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:  # pragma: no cover - platform without dir fds
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write(path: Path, payload: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def encode_record(rec: Record) -> bytes:
    return json.dumps({"k": rec.key, "s": rec.seq}, separators=(",", ":")).encode() + b"\n"


def decode_payload(payload: bytes) -> Record:
    data = json.loads(payload.decode("utf-8"))
    return Record(key=data["k"], seq=data["s"])


def split_complete(data: bytes) -> tuple[list[bytes], int]:
    """Split into newline-terminated records; return them plus bytes used."""
    out: list[bytes] = []
    offset = 0
    while True:
        newline = data.find(b"\n", offset)
        if newline < 0:
            break
        out.append(data[offset:newline + 1])
        offset = newline + 1
    return out, offset


# ---------------------------------------------------------------------------
# Fault-injecting sink


class FaultySink:
    """Append-only output file with torn-write and fence-point injection."""

    def __init__(
        self,
        path: Path,
        crash_at_write: int | None = None,
        crash_after_fence: int | None = None,
    ):
        self.path = path
        self.crash_at_write = crash_at_write
        self.crash_after_fence = crash_after_fence
        self.write_calls = 0
        self.fence_calls = 0

    @property
    def length(self) -> int:
        return self.path.stat().st_size if self.path.exists() else 0

    def read_all(self) -> bytes:
        return self.path.read_bytes() if self.path.exists() else b""

    def truncate(self, length: int) -> None:
        if length > self.length:
            raise ReplayError("cannot grow output on truncate")
        with open(self.path, "r+b") as fh:
            fh.truncate(length)
            fh.flush()
            os.fsync(fh.fileno())

    def append(self, payload: bytes) -> None:
        self.write_calls += 1
        if self.crash_at_write is not None and self.write_calls >= self.crash_at_write:
            half = len(payload) // 2
            if half:
                with open(self.path, "ab") as fh:
                    fh.write(payload[:half])
                    fh.flush()
            raise CrashInjected("power loss during write #%d" % self.write_calls)
        with open(self.path, "ab") as fh:
            fh.write(payload)
            fh.flush()

    def fence(self) -> None:
        self.fence_calls += 1
        if self.path.exists():
            with open(self.path, "rb") as fh:
                os.fsync(fh.fileno())
        _fsync_dir(self.path.parent)
        if self.crash_after_fence is not None and self.fence_calls >= self.crash_after_fence:
            raise CrashInjected("power loss after fence #%d, before confirm" % self.fence_calls)


# ---------------------------------------------------------------------------
# Journal


def _empty_state(total_steps: int) -> dict:
    return {
        "version": 1,
        "total_steps": total_steps,
        "step": 0,
        "completed_steps": 0,
        "out_bytes": 0,
        "inputs": {},
        # cumulative diagnostics, persisted so they survive crashes
        "adopted_total": 0,
        "discarded_total": 0,
        "written_total": 0,
        "resumes": 0,
    }


class Journal:
    def __init__(self, path: Path):
        self.path = path

    def read(self) -> dict | None:
        if not self.path.exists():
            return None
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ReplayError("journal is not valid JSON") from exc

    def write(self, state: dict) -> None:
        _atomic_write(self.path, json.dumps(state, sort_keys=True).encode("utf-8"))


# ---------------------------------------------------------------------------
# Run registry


@dataclass(frozen=True)
class ResolvedRun:
    uid: str
    records: tuple[Record, ...]
    weights: tuple[int, ...]

    @property
    def size(self) -> int:
        return sum(self.weights)


class RunRegistry:
    """Resolve every input/output run referenced by the plan from its payload."""

    def __init__(self, plan: Plan):
        self.runs: dict[str, ResolvedRun] = {}
        for seg in plan.input_segments:
            if not seg.records:
                raise ReplayError("segment %r has no records" % seg.uid)
            run = ResolvedRun(
                uid=seg.uid,
                records=tuple(seg.records),
                weights=allocate_bytes(seg.size, len(seg.records)),
            )
            if seg.uid in self.runs:
                raise ReplayError("duplicate run uid %r" % seg.uid)
            self.runs[seg.uid] = run
        for step in plan.steps:
            streams = []
            for _tape, _pos, uid in step.inputs:
                if uid not in self.runs:
                    raise ReplayError("step %d reads unknown run %r" % (step.index, uid))
                streams.append(self.runs[uid])
            merged = _merge_runs(
                [_Run(r.uid, r.records, r.weights) for r in streams], step.output_uid
            )
            if step.output_uid in self.runs:
                raise ReplayError("output run uid %r already defined" % step.output_uid)
            run = ResolvedRun(step.output_uid, merged.records, merged.rec_bytes)
            if run.size != step.output_size:
                raise ReplayError("step %d output size mismatch" % step.index)
            self.runs[step.output_uid] = run

    def get(self, uid: str) -> ResolvedRun:
        try:
            return self.runs[uid]
        except KeyError as exc:  # pragma: no cover - defensive
            raise ReplayError("unknown run %r" % uid) from exc


# ---------------------------------------------------------------------------
# Replay


@dataclass
class ReplayResult:
    output: tuple[Record, ...]
    bytes_written: int
    records_written: int
    resumes: int
    adopted_records: int
    discarded_bytes: int
    duplicate_seqs: tuple[int, ...]
    journal_final: dict

    def as_dict(self) -> dict:
        return {
            "records": len(self.output),
            "bytes_written": self.bytes_written,
            "records_written": self.records_written,
            "resumes": self.resumes,
            "adopted_records": self.adopted_records,
            "discarded_bytes": self.discarded_bytes,
            "duplicate_seqs": list(self.duplicate_seqs),
            "result_seqs": [r.seq for r in self.output],
        }


def _expected_stream(step, registry: RunRegistry) -> list[tuple[Record, str]]:
    runs = [(uid, registry.get(uid)) for _t, _p, uid in step.inputs]
    merged = _merge_runs(
        [_Run(uid, run.records, run.weights) for uid, run in runs], step.output_uid
    )
    owner: dict[int, str] = {}
    for uid, run in runs:
        for rec in run.records:
            owner[rec.seq] = uid
    return [(rec, owner[rec.seq]) for rec in merged.records]


class Replayer:
    """Execute a plan into ``root``; call :meth:`run` again to resume after a crash."""

    def __init__(
        self,
        plan: Plan,
        root: str | Path,
        crash_at_write: int | None = None,
        crash_after_fence: int | None = None,
        crash_after_commit: int | None = None,
    ):
        self.plan = plan
        if plan.result != "ok":
            raise ReplayError("only a feasible plan can be replayed (got %r)" % plan.result)
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.registry = RunRegistry(plan)
        self.journal = Journal(self.root / "journal.json")
        self.crash_at_write = crash_at_write
        self.crash_after_fence = crash_after_fence
        self.crash_after_commit = crash_after_commit
        self._commit_calls = 0
        self._sink: FaultySink | None = None

    # -- helpers ----------------------------------------------------------
    def _output_path(self, step) -> Path:
        return self.root / ("step%02d_%s.bin" % (step.index, step.output_uid))

    def _load_state(self) -> dict:
        state = self.journal.read()
        if state is None:
            state = _empty_state(len(self.plan.steps))
            self.journal.write(state)
        elif state.get("total_steps") != len(self.plan.steps):
            raise ReplayError("journal belongs to a different plan")
        return state

    def _commit(self, state: dict) -> None:
        self._commit_calls += 1
        self.journal.write(state)
        if self.crash_after_commit is not None and self._commit_calls >= self.crash_after_commit:
            raise CrashInjected("power loss after commit #%d" % self._commit_calls)

    # -- one step ---------------------------------------------------------
    def _run_step(self, step, state: dict) -> dict:
        path = self._output_path(step)
        if not path.exists():
            path.touch()
        self._sink = FaultySink(
            path,
            crash_at_write=self.crash_at_write,
            crash_after_fence=self.crash_after_fence,
        )

        expected = _expected_stream(step, self.registry)
        same_step = state.get("step") == step.index
        confirmed = state.get("inputs", {}) if same_step else {}
        confirmed_count = sum(int(v) for v in confirmed.values())

        durable = path.read_bytes()
        complete, _ = split_complete(durable)
        matched = 0
        keep = 0
        for payload in complete:
            if matched >= len(expected):
                break
            if payload != encode_record(expected[matched][0]):
                break
            matched += 1
            keep += len(payload)

        if matched < confirmed_count:
            raise ReplayError(
                "durable output has %d records but journal confirmed %d"
                % (matched, confirmed_count)
            )
        discarded = len(durable) - keep
        if path.stat().st_size != keep:
            self._sink.truncate(keep)

        consumed: dict[str, int] = {}
        for rec, uid in expected[:matched]:
            consumed[uid] = consumed.get(uid, 0) + 1

        adopted = matched - confirmed_count
        state = dict(state)
        state["step"] = step.index
        state["out_bytes"] = keep
        state["inputs"] = consumed
        state["adopted_total"] = int(state.get("adopted_total", 0)) + adopted
        state["discarded_total"] = int(state.get("discarded_total", 0)) + discarded
        self._commit(state)

        for rec, uid in expected[matched:]:
            payload = encode_record(rec)
            self._sink.append(payload)          # WRITE (may tear)
            self._sink.fence()                  # FENCE (may crash, durable)
            consumed[uid] = consumed.get(uid, 0) + 1
            state["inputs"] = consumed
            state["out_bytes"] = keep + len(payload)
            state["written_total"] = int(state.get("written_total", 0)) + 1
            keep += len(payload)
            self._commit(state)                 # CONFIRM

        state["step"] = step.index + 1
        state["completed_steps"] = step.index + 1
        state["out_bytes"] = 0
        state["inputs"] = {}
        self._commit(state)
        return state

    # -- public -----------------------------------------------------------
    def run(self) -> ReplayResult:
        state = self._load_state()
        # Every call that finds an existing journal after the first is a resume.
        state = dict(state)
        state["runs_started"] = int(state.get("runs_started", 0)) + 1
        self.journal.write(state)

        steps = self.plan.steps
        while state["step"] < len(steps):
            state = self._run_step(steps[state["step"]], state)

        if steps:
            final_path = self._output_path(steps[-1])
            raw = final_path.read_bytes()
        else:
            raw = b""

        payloads, used = split_complete(raw)
        if used != len(raw):
            raise ReplayError("final output has a torn tail")
        output = tuple(decode_payload(p) for p in payloads)
        if not steps:
            # Single run: the tape holding it is the result tape, no copy made.
            output = tuple(self.plan.result_records)

        counts: dict[int, int] = {}
        duplicates: list[int] = []
        for rec in output:
            counts[rec.seq] = counts.get(rec.seq, 0) + 1
            if counts[rec.seq] == 2:
                duplicates.append(rec.seq)

        journal_state = self.journal.read() or {}
        return ReplayResult(
            output=output,
            bytes_written=len(raw),
            records_written=len(output),
            resumes=max(0, int(journal_state.get("runs_started", 1)) - 1),
            adopted_records=int(journal_state.get("adopted_total", 0)),
            discarded_bytes=int(journal_state.get("discarded_total", 0)),
            duplicate_seqs=tuple(duplicates),
            journal_final=journal_state,
        )


def replay_until_quiescent(
    plan: Plan,
    root: str | Path,
    faults: Sequence[dict] = (),
    max_episodes: int = 500,
) -> tuple[ReplayResult, list[str]]:
    """Replay, injecting each fault spec in order, then finish cleanly.

    Every ``fault`` is a keyword dict for :class:`Replayer`.  A crash ends the
    episode; a fresh :class:`Replayer` resumes from the durable journal.  When
    all faults are consumed a clean replay finishes the job.
    """
    log: list[str] = []
    for episode, fault in enumerate(faults, start=1):
        if episode > max_episodes:  # pragma: no cover - guard
            raise ReplayError("too many crash episodes")
        replayer = Replayer(plan, root, **fault)
        try:
            replayer.run()
            log.append("episode %d: completed" % episode)
        except CrashInjected as exc:
            log.append("episode %d: crashed (%s)" % (episode, exc))
    final = Replayer(plan, root).run()
    log.append("final episode: completed")
    return final, log


def recover(plan: Plan, root: str | Path) -> ReplayResult:
    """Resume from the existing journal without injecting new faults."""
    return Replayer(plan, root).run()
