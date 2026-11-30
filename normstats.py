"""Synchronized normalization statistics over sharded micro-batches.

A logical training step may be split into several micro-batches that run on
different workers; the last micro-batch may contain padding samples.  Each
worker reports, per channel, the number of *valid* samples plus their sum and
sum of squares, together with a grouped valid-mask summary, the logical step
identifier, the micro-batch (worker) slot and its attempt number.  This module
folds those reports into

* a per-step normalization decision (mean and **population** variance over all
  valid samples of the step), and
* a persistent running variance that is updated **at most once per logical
  step**, using the **unbiased** sample variance.

The coordinator may re-dispatch a micro-batch or cancel a whole step while the
step is still being collected.  Late reports from superseded attempts are
recognised as stale and never change the statistics.  Every mutation is
appended to a JSON-lines commit log; after a crash the state is rebuilt from
that log without ever applying a step update twice.

See README.md for the full contract, the public API and worked examples.
"""

from __future__ import annotations

import json
import math
import os
import zlib
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

__all__ = [
    "ACCEPTED",
    "REPLACED",
    "DUPLICATE",
    "STALE",
    "OPEN",
    "COMMITTED",
    "CANCELLED",
    "REASSIGN",
    "CANCEL",
    "StatsError",
    "ValidationError",
    "StepStateError",
    "ConflictError",
    "CorruptLogError",
    "ChannelSummary",
    "Attempt",
    "ChannelStepStats",
    "StepStats",
    "RunningState",
    "SubmitResult",
    "CommitResult",
    "DecisionOutcome",
    "TickResult",
    "Normalizer",
    "summarize",
    "channel_summary",
    "combine",
    "IncompleteSiblings",
]

# Submission statuses -------------------------------------------------------
ACCEPTED = "accepted"
REPLACED = "replaced"
DUPLICATE = "duplicate"
STALE = "stale"

# Step states ---------------------------------------------------------------
OPEN = "open"
COMMITTED = "committed"
CANCELLED = "cancelled"

# Coordination decision tags (see ``Normalizer.tick``) ----------------------
REASSIGN = "reassign"
CANCEL = "cancel"

_TOL = 1e-9


class StatsError(Exception):
    """Base class for every error raised by this module."""


class ValidationError(StatsError):
    """A submitted summary is internally inconsistent or malformed."""


class StepStateError(StatsError):
    """The requested operation is not legal for the step's current state."""


class ConflictError(StatsError):
    """The same attempt number was reported twice with different content."""


class CorruptLogError(StatsError):
    """The commit log could not be replayed consistently."""


class IncompleteSiblings(StatsError):
    """A worker asked to normalize before its siblings reported."""


# ---------------------------------------------------------------------------
# numeric helpers
# ---------------------------------------------------------------------------


def _as_float(value: object, what: str) -> float:
    if isinstance(value, bool):
        raise ValidationError(f"{what} must be a number, got a bool")
    try:
        result = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{what} must be a number, got {value!r}") from exc
    if not math.isfinite(result):
        raise ValidationError(f"{what} must be finite, got {value!r}")
    return result


def _as_count(value: object, what: str) -> int:
    if isinstance(value, bool):
        raise ValidationError(f"{what} must be an integer count, got a bool")
    if isinstance(value, float):
        if not math.isfinite(value) or value != int(value):
            raise ValidationError(f"{what} must be an integer count, got {value!r}")
        value = int(value)
    if not isinstance(value, int):
        raise ValidationError(f"{what} must be an integer count, got {value!r}")
    if value < 0:
        raise ValidationError(f"{what} cannot be negative, got {value!r}")
    return value


def _population_variance(count: int, total: float, sum_sq: float) -> float:
    """Population variance ``sum_sq / n - mean**2`` (clamped at zero)."""
    if count <= 0:
        return 0.0
    mean = total / count
    value = (sum_sq - count * mean * mean) / count
    if value < 0.0:
        if value < -_TOL * max(1.0, abs(sum_sq)):
            raise ValidationError(
                "summary is inconsistent: sum_sq is smaller than count * mean**2"
            )
        return 0.0
    return value


def _unbiased(m2: float, count: int) -> float:
    if count < 2:
        return 0.0
    return max(0.0, m2) / (count - 1)


# ---------------------------------------------------------------------------
# input records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChannelSummary:
    """Sufficient statistics of one channel inside one micro-batch attempt.

    ``count`` is the number of *valid* samples; padding samples are not part
    of ``total`` / ``sum_sq``.  ``mask_groups`` maps a mask-group name to the
    number of samples in that group (padding included), e.g.
    ``{"valid": 5, "padding": 3}``.  Group counts are additive across the
    micro-batches of a step; they are not required to partition the slots.
    The reserved group ``"valid"``, when present, must equal ``count``.  A
    channel that is entirely padding is expressed as ``count == 0`` with
    e.g. ``{"padding": 4}``.
    """

    count: int
    total: float
    sum_sq: float
    mask_groups: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        count = _as_count(self.count, "count")
        total = _as_float(self.total, "total")
        sum_sq = _as_float(self.sum_sq, "sum_sq")
        if count == 0 and (abs(total) > _TOL or abs(sum_sq) > _TOL):
            raise ValidationError(
                "a summary with no valid samples must have total=0 and sum_sq=0"
            )
        if sum_sq < 0.0:
            raise ValidationError("sum_sq cannot be negative")
        if count > 0:
            bench = total * total / count
            if sum_sq + _TOL * max(1.0, bench) < bench:
                raise ValidationError(
                    "summary is inconsistent: sum_sq is smaller than total**2 / count"
                )
        groups: Dict[str, int] = {}
        raw_groups = self.mask_groups
        pairs = (raw_groups.items() if isinstance(raw_groups, Mapping)
                 else raw_groups)
        for name, size in pairs:
            if not isinstance(name, str) or not name:
                raise ValidationError(
                    f"mask group names must be non-empty strings, got {name!r}"
                )
            if name in groups:
                raise ValidationError(f"duplicate mask group name {name!r}")
            groups[name] = _as_count(size, f"mask group {name!r}")
        if "valid" in groups and groups["valid"] != count:
            raise ValidationError(
                f"mask group 'valid'={groups['valid']} disagrees with count={count}"
            )
        object.__setattr__(self, "count", count)
        object.__setattr__(self, "total", total)
        object.__setattr__(self, "sum_sq", sum_sq)
        object.__setattr__(self, "mask_groups", groups)

    def group(self, name: str) -> int:
        return int(self.mask_groups.get(name, 0))

    def as_dict(self) -> dict:
        return {"count": self.count, "total": self.total,
                "sum_sq": self.sum_sq, "mask_groups": dict(self.mask_groups)}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> "ChannelSummary":
        return cls(int(data["count"]), float(data["total"]), float(data["sum_sq"]),
                   dict(data.get("mask_groups") or {}))


@dataclass(frozen=True)
class Attempt:
    """One worker attempt for one micro-batch slot of one logical step."""

    logical_step: str
    slot: int
    attempt_no: int
    channels: Mapping[str, ChannelSummary]

    def __post_init__(self) -> None:
        step = str(self.logical_step)
        if not step:
            raise ValidationError("logical_step must be a non-empty string")
        slot = _as_count(self.slot, "slot")
        if slot < 1:
            raise ValidationError("slots are numbered from 1")
        attempt_no = _as_count(self.attempt_no, "attempt_no")
        if attempt_no < 1:
            raise ValidationError("attempt numbers start at 1")
        channels: Dict[str, ChannelSummary] = {}
        for name, summary in dict(self.channels).items():
            if not isinstance(name, str) or not name:
                raise ValidationError("channel names must be non-empty strings")
            if not isinstance(summary, ChannelSummary):
                raise ValidationError(f"channel {name!r} must map to a ChannelSummary")
            channels[name] = summary
        object.__setattr__(self, "logical_step", step)
        object.__setattr__(self, "slot", slot)
        object.__setattr__(self, "attempt_no", attempt_no)
        object.__setattr__(self, "channels", channels)

    def as_dict(self) -> dict:
        return {
            "logical_step": self.logical_step,
            "slot": self.slot,
            "attempt_no": self.attempt_no,
            "channels": {name: summary.as_dict()
                         for name, summary in self.channels.items()},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> "Attempt":
        channels = {str(name): ChannelSummary.from_dict(summary)
                    for name, summary in dict(data["channels"]).items()}
        return cls(str(data["logical_step"]), int(data["slot"]),
                   int(data["attempt_no"]), channels)


def summarize(values: Iterable[float]) -> Tuple[int, float, float]:
    """Return ``(count, total, sum_sq)`` for an iterable of valid samples."""
    vals = [float(v) for v in values]
    for value in vals:
        if not math.isfinite(value):
            raise ValidationError("samples must be finite")
    return (len(vals), math.fsum(vals), math.fsum(v * v for v in vals))


def channel_summary(valid: Sequence[float], padding: int = 0,
                    **groups: int) -> ChannelSummary:
    """Convenience builder from raw valid samples and padding metadata."""
    if padding < 0:
        raise ValidationError("padding cannot be negative")
    count, total, sum_sq = summarize(valid)
    mask = dict(groups)
    if padding:
        mask["padding"] = int(mask.get("padding", 0)) + padding
    mask.setdefault("valid", count)
    return ChannelSummary(count, total, sum_sq, mask)


# ---------------------------------------------------------------------------
# outputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChannelStepStats:
    """Normalization statistics of one channel over a whole logical step."""

    channel: str
    count: int
    total: float
    sum_sq: float
    mean: Optional[float]
    population_variance: Optional[float]
    mask_groups: Mapping[str, int]

    @property
    def has_valid(self) -> bool:
        return self.count > 0


@dataclass(frozen=True)
class StepStats:
    logical_step: str
    channels: Mapping[str, ChannelStepStats]

    def __getitem__(self, channel: str) -> ChannelStepStats:
        return self.channels[channel]

    def __contains__(self, channel: object) -> bool:
        return channel in self.channels


def combine(*parts: StepStats) -> StepStats:
    """Merge several ``StepStats`` into one via the parallel-merge formulas.

    Used by workers to fold their sibling statistics and their own summary;
    ``combine(sibling_stats, own_stats)`` equals ``stats(step)`` up to
    floating-point rounding.
    """
    if not parts:
        raise ValidationError("combine() needs at least one StepStats")
    step_name = parts[0].logical_step
    for part in parts[1:]:
        if part.logical_step != step_name:
            raise ValidationError("cannot combine statistics of different steps")
    channels: Dict[str, ChannelStepStats] = {}
    for part in parts:
        for name, value in part.channels.items():
            previous = channels.get(name)
            if previous is None:
                channels[name] = value
                continue
            count = previous.count + value.count
            total = previous.total + value.total
            sum_sq = previous.sum_sq + value.sum_sq
            groups = dict(previous.mask_groups)
            for group, size in value.mask_groups.items():
                groups[group] = groups.get(group, 0) + size
            if count == 0:
                channels[name] = ChannelStepStats(name, 0, 0.0, 0.0, None, None,
                                                  groups)
            else:
                channels[name] = ChannelStepStats(
                    name, count, total, sum_sq, total / count,
                    _population_variance(count, total, sum_sq), groups)
    return StepStats(step_name, channels)


@dataclass(frozen=True)
class RunningState:
    """Persistent per-channel statistics.

    ``variance`` is the unbiased sample variance over every valid sample that
    has been folded into the running state.  While fewer than two samples have
    been folded, ``variance`` keeps its previous value (``0.0`` before any
    sample is seen); ``count``/``mean``/``m2`` still accumulate so that a
    later fold is identical to folding all samples at once.
    """

    channel: str
    count: int
    mean: float
    m2: float
    variance: float

    def as_dict(self) -> dict:
        return {"channel": self.channel, "count": self.count,
                "mean": self.mean, "m2": self.m2,
                "variance": self.variance}


@dataclass(frozen=True)
class SubmitResult:
    status: str
    slot: int
    attempt_no: int
    reason: Optional[str]
    step_complete: bool

    @property
    def accepted(self) -> bool:
        return self.status in (ACCEPTED, REPLACED)


@dataclass(frozen=True)
class CommitResult:
    logical_step: str
    stats: StepStats
    running: Mapping[str, RunningState]
    # Channels that contributed valid samples to this step's fold.
    updated_channels: Tuple[str, ...]
    # Channels with no valid sample at all in this step: nothing was folded.
    skipped_channels: Mapping[str, str]
    # Channels folded this step whose cumulative valid count is still below
    # two, so the running *variance* kept its previous value.
    held_channels: Mapping[str, str]


@dataclass(frozen=True)
class DecisionOutcome:
    kind: str
    logical_step: str
    slot: Optional[int]
    attempt_no: Optional[int]


@dataclass(frozen=True)
class TickResult:
    decisions: Tuple[DecisionOutcome, ...]
    reports: Tuple[SubmitResult, ...]


# ---------------------------------------------------------------------------
# internal state
# ---------------------------------------------------------------------------


@dataclass
class _Slot:
    slot: int
    min_attempt: int = 1
    # Highest attempt number ever dispatched or seen.  A slot is announced
    # together with the dispatch of its attempt 1, so a re-dispatch issued
    # before any report arrives yields attempt 2 and supersedes attempt 1.
    cursor: int = 1
    current: Optional[Attempt] = None


@dataclass
class _Step:
    logical_step: str
    slots: Dict[int, _Slot]
    order: int = 0
    status: str = OPEN

    def complete(self) -> bool:
        return all(slot.current is not None for slot in self.slots.values())


class Normalizer:
    """Coordinator-side synchronized normalization statistics.

    Parameters
    ----------
    log_path:
        Optional path of the append-only JSON-lines commit log.  When given,
        every accepted report / coordination decision / commit is persisted
        with ``fsync``, and a new instance on the same path recovers the exact
        pre-crash state.
    """

    def __init__(self, log_path: Optional[Union[str, os.PathLike]] = None):
        self._log_path = os.fspath(log_path) if log_path is not None else None
        self._steps: Dict[str, _Step] = {}
        self._running: Dict[str, RunningState] = {}
        self._commits: Dict[str, CommitResult] = {}
        self._seq = 0
        self._order = 0
        self._echo = False  # True while replaying: never re-append to the log
        if self._log_path is not None:
            parent = os.path.dirname(os.path.abspath(self._log_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            self._replay()

    # -- introspection ----------------------------------------------------
    def step_status(self, logical_step: str) -> str:
        return self._step(logical_step).status

    def is_cancelled(self, logical_step: str) -> bool:
        return self._step(logical_step).status == CANCELLED

    def closed_steps(self) -> List[str]:
        return [name for name, step in self._steps.items()
                if step.status == COMMITTED]

    def steps(self) -> List[str]:
        return list(self._steps)

    def slots(self, logical_step: str) -> List[int]:
        return sorted(self._step(logical_step).slots)

    def running(self, channel: str) -> RunningState:
        state = self._running.get(channel)
        if state is None:
            return RunningState(channel, 0, 0.0, 0.0, 0.0)
        return state

    def current_attempt(self, logical_step: str, slot: int) -> Optional[int]:
        """Attempt number currently accepted for a slot, if any."""
        step = self._step(logical_step)
        target = step.slots.get(int(slot))
        if target is None or target.current is None:
            return None
        return target.current.attempt_no

    # -- coordinator API --------------------------------------------------
    def announce(self, logical_step: str,
                 micro_batches: Union[int, Iterable[int]]) -> None:
        """Declare the micro-batch slots of a logical step.

        ``micro_batches`` is either the number of equally numbered slots
        (``1..n``) or an explicit iterable of slot ids.
        """
        name = str(logical_step)
        if not name:
            raise ValidationError("logical_step must be a non-empty string")
        if isinstance(micro_batches, bool) or (
                isinstance(micro_batches, int) and not isinstance(micro_batches, bool)):
            count = _as_count(micro_batches, "micro_batches")
            if count < 1:
                raise ValidationError("a logical step needs at least one micro-batch")
            slot_ids = list(range(1, count + 1))
        else:
            slot_ids = sorted(_as_count(s, "slot") for s in micro_batches)
        if not slot_ids:
            raise ValidationError("a logical step needs at least one micro-batch")
        if slot_ids[0] < 1:
            raise ValidationError("slots are numbered from 1")
        if len(set(slot_ids)) != len(slot_ids):
            raise ValidationError("duplicate slot ids in announcement")
        existing = self._steps.get(name)
        if existing is not None:
            if existing.status == COMMITTED:
                raise StepStateError(f"step {name!r} is already committed")
            if existing.status == CANCELLED:
                raise StepStateError(f"step {name!r} was cancelled")
            if sorted(existing.slots) != slot_ids:
                raise StepStateError(
                    f"step {name!r} was already announced with slots "
                    f"{sorted(existing.slots)}"
                )
            return
        self._order += 1
        self._steps[name] = _Step(name, {s: _Slot(s) for s in slot_ids},
                                  self._order)
        self._record({"op": "announce", "step": name, "slots": slot_ids})

    def submit(self, attempt: Attempt) -> SubmitResult:
        """Commit a micro-batch report, applying the staleness rules."""
        if not isinstance(attempt, Attempt):
            raise TypeError("submit() expects an Attempt")
        step = self._steps.get(attempt.logical_step)
        if step is None:
            return self._result(STALE, attempt.slot, attempt.attempt_no,
                                "unknown_step", False)
        if step.status == CANCELLED:
            return self._result(STALE, attempt.slot, attempt.attempt_no,
                                "step_cancelled", False)
        if step.status == COMMITTED:
            return self._result(STALE, attempt.slot, attempt.attempt_no,
                                "step_committed", False)
        slot = step.slots.get(attempt.slot)
        if slot is None:
            return self._result(STALE, attempt.slot, attempt.attempt_no,
                                "unknown_slot", step.complete())
        if attempt.attempt_no < slot.min_attempt:
            return self._result(STALE, attempt.slot, attempt.attempt_no,
                                "superseded", step.complete())
        if slot.current is not None:
            if attempt.attempt_no < slot.current.attempt_no:
                return self._result(STALE, attempt.slot, attempt.attempt_no,
                                    "superseded", step.complete())
            if attempt.attempt_no == slot.current.attempt_no:
                if attempt.channels == slot.current.channels:
                    return self._result(DUPLICATE, attempt.slot,
                                        attempt.attempt_no, None, step.complete())
                raise ConflictError(
                    f"attempt {attempt.attempt_no} of step "
                    f"{attempt.logical_step!r} slot {attempt.slot} was already "
                    f"accepted with different content"
                )
        replaced = slot.current is not None
        slot.current = attempt
        slot.min_attempt = attempt.attempt_no
        slot.cursor = max(slot.cursor, attempt.attempt_no)
        self._record({"op": "accept", **attempt.as_dict()})
        status = REPLACED if replaced else ACCEPTED
        return self._result(status, attempt.slot, attempt.attempt_no,
                            None, step.complete())

    def reassign(self, logical_step: str, slot: int) -> int:
        """Re-dispatch one micro-batch; return the new attempt number.

        Any attempt ``<=`` the returned number is stale from now on.  A
        previously accepted attempt for the slot (if any) is dropped.
        """
        step = self._step(logical_step)
        if step.status == COMMITTED:
            raise StepStateError(f"step {logical_step!r} is already committed")
        if step.status == CANCELLED:
            raise StepStateError(f"step {logical_step!r} is cancelled")
        target = step.slots.get(int(slot))
        if target is None:
            raise StepStateError(f"step {logical_step!r} has no slot {slot}")
        new_attempt = target.cursor + 1
        target.cursor = new_attempt
        target.min_attempt = new_attempt
        target.current = None
        self._record({"op": "reassign", "step": step.logical_step,
                      "slot": int(slot), "attempt": new_attempt})
        return new_attempt

    def cancel(self, logical_step: str) -> None:
        """Cancel a step; its samples never reach the running statistics."""
        step = self._step(logical_step)
        if step.status == COMMITTED:
            raise StepStateError(f"step {logical_step!r} is already committed")
        if step.status == CANCELLED:
            return
        step.status = CANCELLED
        self._record({"op": "cancel", "step": step.logical_step})

    def tick(self, decisions: Iterable[Sequence[object]] = (),
             reports: Iterable[Attempt] = ()) -> TickResult:
        """Apply one coordinator tick in the fixed order *decisions, reports*.

        A decision is ``(REASSIGN, step, slot)`` or ``(CANCEL, step)``.  All
        decisions take effect *before* the reports of the same tick, which is
        the "re-dispatch and the old attempt's report land in the same tick"
        case: the report of the superseded attempt is then stale.
        """
        outcomes: List[DecisionOutcome] = []
        for decision in decisions:
            if not decision:
                raise StatsError("empty coordination decision")
            kind = decision[0]
            if kind == REASSIGN:
                if len(decision) < 3:
                    raise StatsError("REASSIGN needs (kind, step, slot)")
                slot = int(decision[2])  # type: ignore[arg-type]
                issued = self.reassign(str(decision[1]), slot)
                outcomes.append(DecisionOutcome(REASSIGN, str(decision[1]),
                                                slot, issued))
            elif kind == CANCEL:
                if len(decision) < 2:
                    raise StatsError("CANCEL needs (kind, step)")
                self.cancel(str(decision[1]))
                outcomes.append(DecisionOutcome(CANCEL, str(decision[1]),
                                                None, None))
            else:
                raise StatsError(f"unknown coordination decision {kind!r}")
        results = [self.submit(report) for report in reports]
        return TickResult(tuple(outcomes), tuple(results))

    def commit(self, logical_step: str) -> CommitResult:
        """Close the barrier and fold the step into the running statistics.

        Idempotent: committing an already committed step returns the original
        result and never updates the running statistics again.  A step whose
        collection is not complete, or a cancelled step, raises
        ``StepStateError``.
        """
        step = self._step(logical_step)
        if step.status == CANCELLED:
            raise StepStateError(f"step {logical_step!r} is cancelled")
        if step.status == COMMITTED:
            return self._existing_commit(step)
        if not step.complete():
            missing = sorted(s.slot for s in step.slots.values()
                             if s.current is None)
            raise StepStateError(
                f"step {logical_step!r} is not complete; missing slots {missing}"
            )
        earlier = [name for name, other in self._steps.items()
                   if other is not step and other.status == OPEN
                   and other.order < step.order]
        if earlier:
            # Folding a later step first would reorder the running fold and
            # make recovery non-deterministic.  Steps must close in
            # announcement order (cancelled steps are skipped).
            raise StepStateError(
                f"step {logical_step!r} cannot close before earlier open "
                f"step(s) {sorted(earlier)}"
            )
        stats = self._aggregate(step)
        candidate: Dict[str, RunningState] = {}
        updated: List[str] = []
        skipped: Dict[str, str] = {}
        held: Dict[str, str] = {}
        for channel, channel_stats in stats.channels.items():
            before = self.running(channel)
            if channel_stats.count == 0:
                skipped[channel] = "all_padding"
                candidate[channel] = before
                continue
            merged = _welford_merge(before, channel_stats.count,
                                    channel_stats.total, channel_stats.sum_sq)
            if merged.count < 2:
                held[channel] = "fewer_than_two_running"
                merged = RunningState(channel, merged.count, merged.mean,
                                      merged.m2, before.variance)
            candidate[channel] = merged
            updated.append(channel)
        result = CommitResult(step.logical_step, stats, dict(candidate),
                              tuple(updated), dict(skipped), dict(held))
        # Persist first: a crash between the append and the in-memory update
        # replays this record and applies the fold exactly once.
        self._record({
            "op": "commit",
            "step": step.logical_step,
            "stats": {name: _stats_dict(value)
                      for name, value in stats.channels.items()},
            "running": {name: state.as_dict()
                        for name, state in candidate.items()},
            "updated_channels": updated,
            "skipped_channels": skipped,
            "held_channels": held,
        })
        self._running.update(candidate)
        step.status = COMMITTED
        self._commits[step.logical_step] = result
        return result

    def stats(self, logical_step: str) -> StepStats:
        """Current per-step statistics (partial while the step is open)."""
        return self._aggregate(self._step(logical_step))

    def sibling_stats(self, logical_step: str, slot: int) -> StepStats:
        """Step statistics contributed by the *other* slots only.

        The synchronization protocol is: a worker folds the summaries of its
        siblings, normalizes its own micro-batch with them, then folds its own
        summary in.  ``sibling_stats(step, slot)`` is exactly the sibling
        half, and :func:`combine` is the fold-in.  Because it reads the
        currently accepted attempt of every slot, a re-dispatched slot
        automatically stops contributing its superseded attempt.
        """
        step = self._step(logical_step)
        excluded = int(slot)
        if excluded not in step.slots:
            raise StepStateError(f"step {logical_step!r} has no slot {slot}")
        return self._aggregate(step, skip_slot=excluded)

    def snapshot(self) -> dict:
        """Plain-data copy of the full in-memory state (for tests/diagnostics)."""
        return {
            "steps": {
                name: {
                    "status": step.status,
                    "slots": sorted(step.slots),
                    "attempts": {
                        str(slot.slot): None if slot.current is None
                        else slot.current.as_dict()
                        for slot in step.slots.values()
                    },
                }
                for name, step in self._steps.items()
            },
            "running": {name: state.as_dict()
                        for name, state in self._running.items()},
        }

    # -- internals --------------------------------------------------------
    def _step(self, logical_step: str) -> _Step:
        name = str(logical_step)
        try:
            return self._steps[name]
        except KeyError as exc:
            raise StepStateError(f"unknown logical step {name!r}") from exc

    def _aggregate(self, step: _Step, skip_slot: Optional[int] = None) -> StepStats:
        per_channel: Dict[str, Dict[str, object]] = {}
        for slot in step.slots.values():
            if skip_slot is not None and slot.slot == skip_slot:
                continue
            attempt = slot.current
            if attempt is None:
                continue
            for channel, summary in attempt.channels.items():
                agg = per_channel.setdefault(
                    channel, {"count": 0, "total": 0.0, "sum_sq": 0.0,
                              "groups": {}})
                agg["count"] = int(agg["count"]) + summary.count
                agg["total"] = float(agg["total"]) + summary.total
                agg["sum_sq"] = float(agg["sum_sq"]) + summary.sum_sq
                groups = agg["groups"]
                assert isinstance(groups, dict)
                for group, size in summary.mask_groups.items():
                    groups[group] = int(groups.get(group, 0)) + int(size)
        channels: Dict[str, ChannelStepStats] = {}
        for channel, agg in per_channel.items():
            count = int(agg["count"])
            total = float(agg["total"])
            sum_sq = float(agg["sum_sq"])
            if count > 0:
                mean: Optional[float] = total / count
                pop_var: Optional[float] = _population_variance(count, total, sum_sq)
            else:
                mean = None
                pop_var = None
            channels[channel] = ChannelStepStats(
                channel, count, total, sum_sq, mean, pop_var,
                dict(agg["groups"]),  # type: ignore[arg-type]
            )
        return StepStats(step.logical_step, channels)

    def _existing_commit(self, step: _Step) -> CommitResult:
        cached = self._commits.get(step.logical_step)
        if cached is not None:
            return cached
        # Only reachable if a committed step was created outside ``commit()``
        # (never happens in normal flow), so rebuild a best-effort view.
        stats = self._aggregate(step)
        running = {channel: self.running(channel) for channel in stats.channels}
        updated = tuple(ch for ch in stats.channels if stats.channels[ch].count > 0)
        skipped = {ch: "all_padding"
                   for ch in stats.channels if stats.channels[ch].count == 0}
        result = CommitResult(step.logical_step, stats, running, updated,
                              skipped, {})
        self._commits[step.logical_step] = result
        return result

    def _result(self, status: str, slot: int, attempt_no: int,
                reason: Optional[str], complete: bool) -> SubmitResult:
        return SubmitResult(status, slot, attempt_no, reason, complete)

    # -- persistence ------------------------------------------------------
    def _record(self, payload: dict) -> None:
        if self._echo or self._log_path is None:
            return
        self._seq += 1
        data = dict(payload)
        data["seq"] = self._seq
        line = _encode_record(data)
        with open(self._log_path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def _replay(self) -> None:
        assert self._log_path is not None
        if not os.path.exists(self._log_path):
            return
        records, valid_bytes = _read_log(self._log_path)
        size = os.path.getsize(self._log_path)
        if valid_bytes < size:
            # Drop the torn tail so the next append starts from a clean line.
            with open(self._log_path, "r+b") as handle:
                handle.truncate(valid_bytes)
                handle.flush()
                os.fsync(handle.fileno())
        self._echo = True
        try:
            last_seq = 0
            for record in records:
                seq = record.get("seq")
                if not isinstance(seq, int) or seq <= last_seq:
                    raise CorruptLogError(
                        f"{self._log_path}: record sequence {seq!r} after "
                        f"{last_seq} is not increasing"
                    )
                last_seq = seq
                self._apply_record(record)
            self._seq = last_seq
        finally:
            self._echo = False

    def _apply_record(self, record: Mapping[str, object]) -> None:
        op = record.get("op")
        if op == "announce":
            self.announce(str(record["step"]), list(record["slots"]))  # type: ignore[arg-type]
        elif op == "accept":
            attempt = Attempt.from_dict(record)
            outcome = self.submit(attempt)
            if outcome.status == STALE:
                raise CorruptLogError(
                    f"record {record.get('seq')} replays as stale "
                    f"({outcome.reason})"
                )
        elif op == "reassign":
            issued = self.reassign(str(record["step"]), int(record["slot"]))  # type: ignore[arg-type]
            if "attempt" in record and int(record["attempt"]) != issued:
                raise CorruptLogError(
                    f"record {record.get('seq')}: reassign issued attempt "
                    f"{issued}, log says {record['attempt']}"
                )
        elif op == "cancel":
            self.cancel(str(record["step"]))
        elif op == "commit":
            step = self._step(str(record["step"]))
            if step.status == COMMITTED:
                return  # idempotent: a repeated commit record never re-applies
            result = self.commit(step.logical_step)
            self._verify_commit_record(record, result)
        else:
            raise CorruptLogError(f"unknown log record op {op!r}")

    def _verify_commit_record(self, record: Mapping[str, object],
                              result: CommitResult) -> None:
        where = f"commit record {record.get('seq')}"
        recorded = record.get("running") or {}
        if set(recorded) != set(result.running):
            raise CorruptLogError(f"{where}: channel set mismatch")
        for channel, state in result.running.items():
            expected = recorded[channel]
            _check_close(state, RunningState(
                channel, int(expected["count"]), float(expected["mean"]),
                float(expected["m2"]), float(expected["variance"]),
            ), where)
        recorded_stats = record.get("stats") or {}
        if set(recorded_stats) != set(result.stats.channels):
            raise CorruptLogError(f"{where}: step channel set mismatch")
        for channel, expected in recorded_stats.items():
            actual = result.stats.channels[channel]
            if int(expected["count"]) != actual.count:
                raise CorruptLogError(f"{where}: {channel!r} count mismatch")
            scale = max(1.0, abs(actual.total), abs(actual.sum_sq))
            if abs(float(expected["total"]) - actual.total) > 1e-9 * scale:
                raise CorruptLogError(f"{where}: {channel!r} total mismatch")
            if abs(float(expected["sum_sq"]) - actual.sum_sq) > 1e-9 * scale:
                raise CorruptLogError(f"{where}: {channel!r} sum_sq mismatch")
            if dict(expected["mask_groups"]) != dict(actual.mask_groups):
                raise CorruptLogError(f"{where}: {channel!r} mask groups mismatch")


# ---------------------------------------------------------------------------
# module helpers
# ---------------------------------------------------------------------------


def _welford_merge(before: RunningState, count: int, total: float,
                   sum_sq: float) -> RunningState:
    """Merge a batch's sufficient statistics into a running Welford state."""
    mean_b = total / count
    m2_b = sum_sq - count * mean_b * mean_b
    if m2_b < 0.0:
        if m2_b < -_TOL * max(1.0, abs(sum_sq)):
            raise ValidationError("batch summary is inconsistent")
        m2_b = 0.0
    n_a, n_b = before.count, count
    n = n_a + n_b
    delta = mean_b - before.mean
    m2 = before.m2 + m2_b + delta * delta * n_a * n_b / n
    if m2 < 0.0:
        m2 = 0.0
    mean = before.mean + delta * n_b / n
    return RunningState(before.channel, n, mean, m2, _unbiased(m2, n))


def _encode_record(record: Mapping[str, object]) -> str:
    body = json.dumps(record, sort_keys=True, allow_nan=False)
    crc = zlib.crc32(body.encode("utf-8")) & 0xFFFFFFFF
    return json.dumps({"crc": crc, "body": body}, sort_keys=True, allow_nan=False)


def _decode_record(text: str) -> dict:
    outer = json.loads(text)
    body = outer["body"]
    expected = int(outer["crc"])
    if zlib.crc32(body.encode("utf-8")) & 0xFFFFFFFF != expected:
        raise ValueError("checksum mismatch")
    record = json.loads(body)
    if not isinstance(record, dict) or "op" not in record:
        raise ValueError("malformed record")
    return record


def _read_log(path: str) -> Tuple[List[dict], int]:
    """Read a commit log, tolerating a torn final append.

    Returns ``(records, valid_byte_length)``.  ``valid_byte_length`` is the
    position just past the last complete, durable record; the caller truncates
    the file to it so that a later append cannot be glued onto a torn tail.
    A trailing line without a newline, or one that fails to decode as the
    *last* line, is treated as torn and dropped.
    """
    with open(path, "rb") as handle:
        raw_bytes = handle.read()
    raw_lines = raw_bytes.splitlines(keepends=True)
    records: List[dict] = []
    valid_bytes = 0
    offset = 0
    total = len(raw_lines)
    for index, raw_bytes_line in enumerate(raw_lines):
        offset += len(raw_bytes_line)
        try:
            raw = raw_bytes_line.decode("utf-8")
        except UnicodeDecodeError as exc:
            if index == total - 1:
                break
            raise CorruptLogError(
                f"{path}:{index + 1}: invalid UTF-8"
            ) from exc
        text = raw.strip()
        if not text:
            valid_bytes = offset
            continue
        try:
            if not raw.endswith("\n"):
                raise ValueError("torn trailing line")
            record = _decode_record(text)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            if index == total - 1:
                # A crash while appending: the trailing partial record was
                # never durable, ignore it; the caller truncates it away.
                break
            raise CorruptLogError(
                f"{path}:{index + 1}: malformed log line"
            ) from exc
        records.append(record)
        valid_bytes = offset
    return records, valid_bytes


def _stats_dict(stats: ChannelStepStats) -> dict:
    return {"channel": stats.channel, "count": stats.count,
            "total": stats.total, "sum_sq": stats.sum_sq,
            "mean": stats.mean, "population_variance": stats.population_variance,
            "mask_groups": dict(stats.mask_groups)}


def _check_close(left: RunningState, right: RunningState, where: str) -> None:
    if left.count != right.count:
        raise CorruptLogError(
            f"{where}: running count {left.count} != recorded {right.count}"
        )
    scale = max(1.0, abs(left.mean), abs(right.mean), abs(left.m2), abs(right.m2))
    if abs(left.mean - right.mean) > 1e-7 * scale:
        raise CorruptLogError(f"{where}: running mean mismatch")
    if abs(left.m2 - right.m2) > 1e-7 * scale:
        raise CorruptLogError(f"{where}: running m2 mismatch")
    if abs(left.variance - right.variance) > 1e-7 * scale:
        raise CorruptLogError(f"{where}: running variance mismatch")
