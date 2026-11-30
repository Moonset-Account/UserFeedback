"""Resynchronisation state machine for clock-drifting OTP tokens.

The model
---------
A hardware/software token counts fixed ``period``-second cells.  The console has
its own monotonic clock, which is ``(restart_seq, mono)``: ``mono`` is the
monotonic reading in seconds and ``restart_seq`` is bumped every time that
monotonic clock restarts (process/device restart).  The console's estimate of
the token cell at a sampling instant is::

    base_cell = mono // period

The token may be offset from that estimate.  ``OffsetInterval`` is the token's
allowed offset window (in cells, inclusive).  A *synthetic verifier* is handed
the candidate cells and reports, for every checked cell, whether the OTP the
user presented matches that cell (``VerifierReport``).

A resynchronisation transaction collects exactly two user-confirmed sampling
instants:

* The first reading may map to several candidate cells (several offsets).
* The second reading must be compatible with *the same offset trajectory*: the
  offset may move by at most ``max_drift`` cells (default 1) between the two
  readings.

The surviving end states are the second-reading offsets reachable through at
least one compatible trajectory.

Admission rules
---------------
* Exactly one surviving end state -> the transaction becomes ``READY`` and may
  be confirmed; confirmation burns every cell the verifier matched in either
  reading (a match means that OTP was valid for that cell, in-window or not).
  Otherwise a later clock rollback could bring an unburned cell back into the
  window and admit it again.
* More than one surviving end state -> ``PENDING_REVIEW``; nothing is burned,
  the transaction stays parked for a human.
* No surviving trajectory -> rejected with ``REJECT_NO_MATCH``; the offending
  reading is not recorded so the user may resample.
* Console timestamps must strictly increase in ``(restart_seq, mono)`` order.
  A non-increasing timestamp is a clock rollback (``REJECT_ROLLBACK``).
* A cell in the consumed set can never be admitted again, even after a restart
  whose monotonic clock replays an earlier range (``REJECT_REPLAY``).
* A transaction is bound to the token generation, the offset window, the
  period and the drift budget captured at ``begin``.  ``submit``, ``confirm``
  and ``restore`` all verify them, so a token that was re-provisioned or
  reconfigured while the resync transaction was parked cannot be confirmed
  (``REJECT_GENERATION`` / ``REJECT_STATE``).
* ``restore`` re-derives every derived field (offsets, trajectories, matched
  cells, state) from the persisted raw samples and refuses evidence that
  disagrees with its own payload.

This module performs no I/O, no network access and no cryptography: the
verifier results are supplied by the caller.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Iterable


__all__ = [
    "AdmissionResult",
    "OffsetInterval",
    "ResyncEngine",
    "ResyncTransaction",
    "Sample",
    "Status",
    "TransactionState",
    "VerifierReport",
    "base_cell",
    "candidate_offsets",
    "compatible_trajectories",
    "matched_window_cells",
    "presented_cells",
]


class Status(str, Enum):
    """Outcome of a submit / confirm / restore operation."""

    RECORDED = "recorded"
    READY = "ready"
    ADMIT = "admit"
    PENDING_REVIEW = "pending_review"
    REJECT_NO_MATCH = "reject_no_match"
    REJECT_ROLLBACK = "reject_rollback"
    REJECT_REPLAY = "reject_replay"
    REJECT_GENERATION = "reject_generation"
    REJECT_STATE = "reject_state"


class TransactionState(str, Enum):
    """Lifecycle of a resynchronisation transaction."""

    COLLECTING = "collecting"
    READY = "ready"
    PENDING_REVIEW = "pending_review"
    ADMITTED = "admitted"
    ABORTED = "aborted"


_FINISHED_STATES = frozenset({TransactionState.ADMITTED, TransactionState.ABORTED})


def _as_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {value!r}")
    return value


@dataclass(frozen=True)
class OffsetInterval:
    """Inclusive range of token offsets, measured in counter cells."""

    low: int
    high: int

    def __post_init__(self) -> None:
        low = _as_int(self.low, "low")
        high = _as_int(self.high, "high")
        if low > high:
            raise ValueError(f"offset interval is empty: low={low} > high={high}")
        object.__setattr__(self, "low", low)
        object.__setattr__(self, "high", high)

    def __contains__(self, offset: object) -> bool:
        return (
            isinstance(offset, int)
            and not isinstance(offset, bool)
            and self.low <= offset <= self.high
        )

    def as_tuple(self) -> tuple[int, int]:
        return (self.low, self.high)

    @classmethod
    def coerce(cls, value: object) -> "OffsetInterval":
        if isinstance(value, cls):
            return value
        if isinstance(value, (tuple, list)) and len(value) == 2:
            return cls(value[0], value[1])
        raise TypeError(
            "allowed must be an OffsetInterval or a (low, high) pair, "
            f"got {value!r}"
        )


@dataclass(frozen=True)
class VerifierReport:
    """Synthetic verifier result: ``cell -> matched`` for every checked cell."""

    matches: Mapping[int, bool]

    def __post_init__(self) -> None:
        if not isinstance(self.matches, Mapping):
            raise TypeError(f"matches must be a mapping, got {self.matches!r}")
        cleaned: dict[int, bool] = {}
        for cell, matched in self.matches.items():
            cell = _as_int(cell, "cell")
            cleaned[cell] = bool(matched)
        object.__setattr__(self, "matches", MappingProxyType(cleaned))

    @classmethod
    def from_matched(cls, cells: Iterable[int]) -> "VerifierReport":
        return cls({cell: True for cell in cells})

    @property
    def matched_cells(self) -> tuple[int, ...]:
        return tuple(sorted(cell for cell, matched in self.matches.items() if matched))


@dataclass(frozen=True)
class Sample:
    """One user-confirmed sampling instant plus the verifier result."""

    mono: int
    restart_seq: int = 0
    report: VerifierReport | Mapping[int, bool] = field(kw_only=True)

    def __post_init__(self) -> None:
        mono = _as_int(self.mono, "mono")
        restart_seq = _as_int(self.restart_seq, "restart_seq")
        if mono < 0:
            raise ValueError(f"mono must be >= 0, got {mono}")
        if restart_seq < 0:
            raise ValueError(f"restart_seq must be >= 0, got {restart_seq}")
        report = self.report
        if isinstance(report, VerifierReport):
            pass
        elif isinstance(report, Mapping):
            report = VerifierReport(report)
        else:
            raise TypeError(
                "report must be a VerifierReport or a cell->bool mapping, "
                f"got {report!r}"
            )
        object.__setattr__(self, "mono", mono)
        object.__setattr__(self, "restart_seq", restart_seq)
        object.__setattr__(self, "report", report)

    @property
    def clock_key(self) -> tuple[int, int]:
        return (self.restart_seq, self.mono)


@dataclass(frozen=True)
class AdmissionResult:
    """What happened, which offsets remain and which cells are consumed."""

    status: Status
    detail: str
    remaining_offsets: tuple[int, ...] = ()
    trajectories: tuple[tuple[int, int], ...] = ()
    consumed_cells: tuple[int, ...] = ()
    newly_consumed_cells: tuple[int, ...] = ()
    matched_cells: tuple[int, ...] = ()
    transaction_state: TransactionState | None = None
    generation: int | None = None

    @property
    def admitted(self) -> bool:
        return self.status is Status.ADMIT


def base_cell(mono: int, period: int) -> int:
    """Console-derived token cell at monotonic instant ``mono``."""

    _as_int(mono, "mono")
    period = _as_int(period, "period")
    if period <= 0:
        raise ValueError(f"period must be > 0, got {period}")
    return mono // period


def matched_window_cells(
    sample: Sample, period: int, allowed: OffsetInterval
) -> frozenset[int]:
    """Cells the verifier matched that fall inside the allowed offset window."""

    base = base_cell(sample.mono, period)
    return frozenset(
        cell
        for cell in sample.report.matched_cells
        if (cell - base) in allowed
    )


def presented_cells(sample: Sample) -> frozenset[int]:
    """Every cell the verifier matched, window or not.

    A match means the presented OTP was valid for that cell, so it must be
    burned even when the offset puts it outside the current window: the window
    moves with the console clock, and an unburned cell could become admissible
    again later in the same timeline.
    """

    return frozenset(sample.report.matched_cells)


def candidate_offsets(
    sample: Sample, period: int, allowed: OffsetInterval
) -> frozenset[int]:
    """Offsets in the allowed window that the verifier matched at ``sample``."""

    base = base_cell(sample.mono, period)
    return frozenset(cell - base for cell in matched_window_cells(sample, period, allowed))


def compatible_trajectories(
    first_offsets: Iterable[int],
    second_offsets: Iterable[int],
    max_drift: int = 1,
) -> tuple[tuple[int, int], ...]:
    """All ``(offset_at_first, offset_at_second)`` pairs within ``max_drift``."""

    max_drift = _as_int(max_drift, "max_drift")
    if max_drift < 0:
        raise ValueError(f"max_drift must be >= 0, got {max_drift}")
    first = tuple(sorted(set(first_offsets)))
    second = tuple(sorted(set(second_offsets)))
    return tuple(
        (a, b)
        for a in first
        for b in second
        if abs(b - a) <= max_drift
    )


@dataclass
class ResyncTransaction:
    """Evidence collected for one resynchronisation attempt."""

    txn_id: str
    generation: int
    allowed: OffsetInterval
    period: int
    max_drift: int = 1
    state: TransactionState = TransactionState.COLLECTING
    samples: list[Sample] = field(default_factory=list)
    trajectories: tuple[tuple[int, int], ...] = ()
    remaining_offsets: tuple[int, ...] = ()
    matched_cells: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        self.max_drift = _as_int(self.max_drift, "max_drift")
        if self.max_drift < 0:
            raise ValueError(f"max_drift must be >= 0, got {self.max_drift}")

    def to_dict(self) -> dict[str, Any]:
        """JSON-compatible snapshot; feed to :meth:`ResyncEngine.restore`."""

        return {
            "txn_id": self.txn_id,
            "generation": self.generation,
            "allowed": list(self.allowed.as_tuple()),
            "period": self.period,
            "max_drift": self.max_drift,
            "state": self.state.value,
            "samples": [
                {
                    "mono": sample.mono,
                    "restart_seq": sample.restart_seq,
                    "matches": {
                        str(cell): matched
                        for cell, matched in sorted(sample.report.matches.items())
                    },
                }
                for sample in self.samples
            ],
            "trajectories": [list(pair) for pair in self.trajectories],
            "remaining_offsets": list(self.remaining_offsets),
            "matched_cells": list(self.matched_cells),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)

    def evidence_key(self) -> tuple[Any, ...]:
        """Identity of the raw evidence, ignoring derived fields.

        Two payloads that describe the same samples, token binding and
        parameters produce the same key, so a repeated restore is recognised
        while edited evidence is not.
        """

        return (
            self.txn_id,
            self.generation,
            self.allowed.as_tuple(),
            self.period,
            self.max_drift,
            tuple(
                (sample.restart_seq, sample.mono,
                 tuple(sorted(sample.report.matches.items())))
                for sample in self.samples
            ),
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ResyncTransaction":
        if not isinstance(payload, Mapping):
            raise TypeError(f"payload must be a mapping, got {payload!r}")
        try:
            txn_id = payload["txn_id"]
            generation = _as_int(payload["generation"], "generation")
            allowed = OffsetInterval.coerce(payload["allowed"])
            period = _as_int(payload["period"], "period")
            max_drift = _as_int(payload.get("max_drift", 1), "max_drift")
            state = TransactionState(payload["state"])
        except KeyError as exc:
            raise ValueError(f"payload is missing {exc.args[0]!r}") from exc
        if not isinstance(txn_id, str) or not txn_id:
            raise ValueError(f"txn_id must be a non-empty string, got {txn_id!r}")
        if generation < 0:
            raise ValueError(f"generation must be >= 0, got {generation}")
        if period <= 0:
            raise ValueError(f"period must be > 0, got {period}")

        samples: list[Sample] = []
        for raw in payload.get("samples", ()):
            if not isinstance(raw, Mapping):
                raise TypeError(f"sample must be a mapping, got {raw!r}")
            raw_matches = raw.get("matches", {})
            if not isinstance(raw_matches, Mapping):
                raise TypeError(f"sample matches must be a mapping, got {raw_matches!r}")
            matches = {int(cell): bool(matched) for cell, matched in raw_matches.items()}
            samples.append(
                Sample(
                    mono=_as_int(raw.get("mono"), "mono"),
                    restart_seq=_as_int(raw.get("restart_seq"), "restart_seq"),
                    report=matches,
                )
            )
        if len(samples) > 2:
            raise ValueError("a transaction may hold at most two samples")

        trajectories = tuple(
            (_as_int(pair[0], "trajectory offset"), _as_int(pair[1], "trajectory offset"))
            for pair in payload.get("trajectories", ())
        )
        remaining = tuple(
            _as_int(value, "remaining offset")
            for value in payload.get("remaining_offsets", ())
        )
        matched_cells = tuple(
            _as_int(value, "matched cell")
            for value in payload.get("matched_cells", ())
        )
        return cls(
            txn_id=txn_id,
            generation=generation,
            allowed=allowed,
            period=period,
            max_drift=max_drift,
            state=state,
            samples=samples,
            trajectories=trajectories,
            remaining_offsets=remaining,
            matched_cells=matched_cells,
        )

    @classmethod
    def from_json(cls, text: str) -> "ResyncTransaction":
        return cls.from_dict(json.loads(text))


class ResyncEngine:
    """Console-side state: token parameters, consumed cells, clock high-water."""

    def __init__(
        self,
        *,
        period: int = 30,
        allowed: OffsetInterval | tuple[int, int] | list[int] = (-1, 1),
        generation: int = 1,
        consumed_cells: Iterable[int] = (),
        high_water: tuple[int, int] | None = None,
        max_drift: int = 1,
    ) -> None:
        period = _as_int(period, "period")
        if period <= 0:
            raise ValueError(f"period must be > 0, got {period}")
        max_drift = _as_int(max_drift, "max_drift")
        if max_drift < 0:
            raise ValueError(f"max_drift must be >= 0, got {max_drift}")
        generation = _as_int(generation, "generation")
        if generation < 0:
            raise ValueError(f"generation must be >= 0, got {generation}")

        consumed: set[int] = set()
        for cell in consumed_cells:
            consumed.add(_as_int(cell, "consumed cell"))

        if high_water is None:
            water: tuple[int, int] | None = None
        else:
            restart_seq = _as_int(high_water[0], "restart_seq")
            mono = _as_int(high_water[1], "mono")
            if restart_seq < 0 or mono < 0:
                raise ValueError("high_water values must be >= 0")
            water = (restart_seq, mono)

        self.period = period
        self.allowed = OffsetInterval.coerce(allowed)
        self.generation = generation
        self.max_drift = max_drift
        self._consumed = consumed
        self._high_water = water
        self._transactions: dict[str, ResyncTransaction] = {}
        self._next_id = 1

    # -- read-only views -------------------------------------------------
    @property
    def consumed_cells(self) -> tuple[int, ...]:
        return tuple(sorted(self._consumed))

    @property
    def high_water(self) -> tuple[int, int] | None:
        return self._high_water

    # -- lifecycle -------------------------------------------------------
    def begin(self) -> ResyncTransaction:
        """Open a transaction bound to the engine's current token generation."""

        txn = ResyncTransaction(
            txn_id=f"txn-{self._next_id:04d}",
            generation=self.generation,
            allowed=self.allowed,
            period=self.period,
            max_drift=self.max_drift,
        )
        self._next_id += 1
        self._transactions[txn.txn_id] = txn
        return txn

    def submit(self, txn: ResyncTransaction, sample: Sample) -> AdmissionResult:
        """Record one sampling instant and report the current candidate set."""

        self._require_owned(txn)
        if not isinstance(sample, Sample):
            raise TypeError(f"sample must be a Sample, got {sample!r}")
        if txn.state in _FINISHED_STATES:
            return self._result(
                Status.REJECT_STATE, "transaction is already finished", txn
            )
        if txn.generation != self.generation:
            txn.state = TransactionState.ABORTED
            return self._result(
                Status.REJECT_GENERATION,
                "token generation changed: transaction was bound to generation "
                f"{txn.generation}, console reports {self.generation}",
                txn,
            )
        if len(txn.samples) >= 2:
            return self._result(
                Status.REJECT_STATE,
                "both user-confirmed samples are already recorded",
                txn,
            )

        key = sample.clock_key
        if self._high_water is not None and key <= self._high_water:
            return self._result(
                Status.REJECT_ROLLBACK,
                "console timestamp did not advance: "
                f"{key} is not after {self._high_water}; refusing a clock rollback",
                txn,
            )
        # The console observed this instant; a stale reading was not observed.
        self._high_water = key

        offsets = candidate_offsets(sample, txn.period, txn.allowed)
        if not offsets:
            return self._result(
                Status.REJECT_NO_MATCH,
                "verifier matched no cell inside the allowed offset interval "
                f"{txn.allowed.as_tuple()}",
                txn,
            )

        # A match on a spent cell means the presented OTP was already used,
        # regardless of where the console clock now places it.  Refuse before
        # any offset is derived from that reading.
        replayed = sorted(
            cell for cell in presented_cells(sample) if cell in self._consumed
        )
        if replayed:
            txn.state = TransactionState.ABORTED
            return self._result(
                Status.REJECT_REPLAY,
                "reading matches already consumed cell(s) "
                f"{replayed}; refusing a clock-rollback replay",
                txn,
            )

        if not txn.samples:
            txn.samples.append(sample)
            txn.trajectories = ()
            txn.remaining_offsets = tuple(sorted(offsets))
            txn.matched_cells = tuple(sorted(presented_cells(sample)))
            txn.state = TransactionState.COLLECTING
            return self._result(
                Status.RECORDED,
                f"first reading recorded; offsets {txn.remaining_offsets} remain",
                txn,
            )

        first = txn.samples[0]
        first_offsets = candidate_offsets(first, txn.period, txn.allowed)
        trajectories = compatible_trajectories(
            first_offsets, offsets, txn.max_drift
        )
        if not trajectories:
            return self._result(
                Status.REJECT_NO_MATCH,
                "second reading is not compatible with any trajectory of the "
                f"first reading (max drift {txn.max_drift} cell(s)); "
                "the reading was not recorded",
                txn,
            )

        txn.samples.append(sample)
        txn.trajectories = trajectories
        txn.remaining_offsets = tuple(sorted({second for _, second in trajectories}))
        cells = presented_cells(first) | presented_cells(sample)
        txn.matched_cells = tuple(sorted(cells))

        if len(txn.remaining_offsets) == 1:
            txn.state = TransactionState.READY
            return self._result(
                Status.READY,
                "a single end state remains; awaiting confirmation",
                txn,
            )

        txn.state = TransactionState.PENDING_REVIEW
        return self._result(
            Status.PENDING_REVIEW,
            "evidence points at several end states; manual review required",
            txn,
        )

    def confirm(
        self, txn: ResyncTransaction, *, generation: int | None = None
    ) -> AdmissionResult:
        """Verify the token generation and, if unambiguous, burn the cells."""

        self._require_owned(txn)
        current_generation = (
            self.generation
            if generation is None
            else _as_int(generation, "generation")
        )
        if txn.state not in (TransactionState.READY, TransactionState.PENDING_REVIEW):
            return self._result(
                Status.REJECT_STATE,
                "transaction is not awaiting confirmation",
                txn,
            )
        if current_generation != txn.generation:
            txn.state = TransactionState.ABORTED
            return self._result(
                Status.REJECT_GENERATION,
                "token generation changed: transaction was bound to generation "
                f"{txn.generation}, console reports {current_generation}",
                txn,
            )
        if txn.state is TransactionState.PENDING_REVIEW:
            return self._result(
                Status.PENDING_REVIEW,
                "several end states remain; refusing to consume cells",
                txn,
            )

        replay = [cell for cell in txn.matched_cells if cell in self._consumed]
        if replay:
            txn.state = TransactionState.ABORTED
            return self._result(
                Status.REJECT_REPLAY,
                "transaction would reuse already consumed cell(s) "
                f"{replay}; refusing a clock-rollback replay",
                txn,
            )

        newly = [cell for cell in txn.matched_cells if cell not in self._consumed]
        self._consumed.update(newly)
        txn.state = TransactionState.ADMITTED
        return self._result(
            Status.ADMIT,
            f"resynchronised to offset {txn.remaining_offsets[0]}",
            txn,
            newly_consumed=newly,
        )

    def restore(
        self, payload: Mapping[str, Any] | str, *, generation: int | None = None
    ) -> tuple[ResyncTransaction, AdmissionResult]:
        """Restore a persisted transaction and verify its token generation.

        ``payload`` is either :meth:`ResyncTransaction.to_dict` output or its
        JSON text.  The generation check happens *before* the transaction may
        be confirmed, so a re-provisioned token cannot complete a stale resync.
        """

        if isinstance(payload, str):
            txn = ResyncTransaction.from_json(payload)
        else:
            txn = ResyncTransaction.from_dict(payload)

        current_generation = (
            self.generation
            if generation is None
            else _as_int(generation, "generation")
        )

        existing = self._transactions.get(txn.txn_id)
        if existing is not None:
            if existing.state is TransactionState.ADMITTED:
                return existing, self._result(
                    Status.REJECT_REPLAY,
                    "a transaction with this id was already admitted; refusing "
                    "to restore it again",
                    existing,
                )
            if existing.state is TransactionState.ABORTED:
                return existing, self._result(
                    Status.REJECT_STATE,
                    "a transaction with this id was already aborted; refusing "
                    "to revive it",
                    existing,
                )
            if existing.evidence_key() != txn.evidence_key():
                return existing, self._result(
                    Status.REJECT_STATE,
                    "a different transaction with this id is already known; "
                    "refusing to overwrite its evidence",
                    existing,
                )
            # Same evidence restored again: keep the live object so callers
            # holding a previously restored handle can keep using it.
            txn = existing

        self._transactions[txn.txn_id] = txn

        if txn.state in _FINISHED_STATES:
            return txn, self._result(
                Status.REJECT_STATE,
                f"transaction is already {txn.state.value}",
                txn,
            )
        if (
            txn.period != self.period
            or txn.allowed != self.allowed
            or txn.max_drift != self.max_drift
        ):
            txn.state = TransactionState.ABORTED
            return txn, self._result(
                Status.REJECT_STATE,
                "transaction parameters do not belong to this token "
                f"(period {txn.period}, allowed {txn.allowed.as_tuple()}, "
                f"max drift {txn.max_drift})",
                txn,
            )
        if txn.generation != current_generation:
            txn.state = TransactionState.ABORTED
            return txn, self._result(
                Status.REJECT_GENERATION,
                "token generation changed while the transaction was parked: "
                f"bound to {txn.generation}, console reports {current_generation}",
                txn,
            )

        # Never trust the derived fields in a persisted payload: recompute
        # them from the raw verifier evidence before the transaction may be
        # confirmed.
        invalid = self._recompute(txn)
        if invalid is not None:
            txn.state = TransactionState.ABORTED
            return txn, self._result(Status.REJECT_STATE, invalid, txn)

        # Those instants were observed by the console, so they also raise the
        # rollback high-water mark for subsequent samples.
        for observed in txn.samples:
            if self._high_water is None or observed.clock_key > self._high_water:
                self._high_water = observed.clock_key

        if txn.state is TransactionState.READY:
            status = Status.READY
        elif txn.state is TransactionState.PENDING_REVIEW:
            status = Status.PENDING_REVIEW
        else:
            status = Status.RECORDED
        return txn, self._result(
            status,
            "transaction restored; token generation verified",
            txn,
        )

    # -- internals -------------------------------------------------------
    def _recompute(self, txn: ResyncTransaction) -> str | None:
        """Re-derive the evidence fields from the raw samples.

        Returns an error message when the persisted view is inconsistent with
        its own evidence (i.e. it was edited), else ``None``.
        """

        samples = txn.samples
        for earlier, later in zip(samples, samples[1:]):
            if later.clock_key <= earlier.clock_key:
                return "persisted samples are not in console-clock order"

        if len(samples) < 2:
            state = TransactionState.COLLECTING
            trajectories: tuple[tuple[int, int], ...] = ()
            if samples:
                offsets = candidate_offsets(samples[0], txn.period, txn.allowed)
                if not offsets:
                    return "first sample matches no cell inside the offset interval"
                remaining = tuple(sorted(offsets))
                matched = tuple(sorted(presented_cells(samples[0])))
            else:
                remaining = ()
                matched = ()
        else:
            first, second = samples
            first_offsets = candidate_offsets(first, txn.period, txn.allowed)
            second_offsets = candidate_offsets(second, txn.period, txn.allowed)
            trajectories = compatible_trajectories(
                first_offsets, second_offsets, txn.max_drift
            )
            if not trajectories:
                return "persisted samples have no compatible trajectory"
            remaining = tuple(sorted({end for _, end in trajectories}))
            matched = tuple(sorted(presented_cells(first) | presented_cells(second)))
            state = (
                TransactionState.READY
                if len(remaining) == 1
                else TransactionState.PENDING_REVIEW
            )

        if (
            txn.state is not state
            or txn.remaining_offsets != remaining
            or txn.trajectories != trajectories
            or txn.matched_cells != matched
        ):
            return "persisted transaction fields disagree with its evidence"
        return None

    def _require_owned(self, txn: ResyncTransaction) -> None:
        if not isinstance(txn, ResyncTransaction):
            raise TypeError(f"txn must be a ResyncTransaction, got {txn!r}")
        if self._transactions.get(txn.txn_id) is not txn:
            raise ValueError(
                f"transaction {txn.txn_id!r} does not belong to this engine; "
                "use restore() for persisted transactions"
            )

    def _result(
        self,
        status: Status,
        detail: str,
        txn: ResyncTransaction,
        *,
        newly_consumed: Iterable[int] = (),
    ) -> AdmissionResult:
        return AdmissionResult(
            status=status,
            detail=detail,
            remaining_offsets=tuple(txn.remaining_offsets),
            trajectories=tuple(txn.trajectories),
            consumed_cells=self.consumed_cells,
            newly_consumed_cells=tuple(sorted(newly_consumed)),
            matched_cells=tuple(txn.matched_cells),
            transaction_state=txn.state,
            generation=txn.generation,
        )
