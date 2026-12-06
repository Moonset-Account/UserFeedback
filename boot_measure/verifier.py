"""Replay engine and public entry point for boot-measurement verification.

Replay rule (the task's extension formula) for a normal event targeting
coordinate ``(library, register)`` whose library uses algorithm ``alg``::

    event_digest = H_alg(event.payload)          if raw payload is retained
                 = retained digests[alg|library]  otherwise
    new_register = H_alg(old_register || event_digest)

Coordinates are independent chains keyed by ``(library, register)``; gap
findings are keyed the same way, so two libraries referencing the same
payload can never overwrite one another's evidence conclusions.
"""

from __future__ import annotations

import dataclasses
import hashlib
from dataclasses import dataclass, field
from typing import Any

from .encoding import BootVerificationError, to_hex
from .model import (
    Checkpoint,
    CheckpointResult,
    CoordinateResult,
    EffectRecord,
    EffectStatus,
    Event,
    EventKind,
    EventRecord,
    GapFinding,
    BootInput,
    LibrarySpec,
    VerificationReport,
    Verdict,
)

__all__ = ["ReplayEngine", "verify_boot", "verify_boot_batch"]

Coord = tuple[str, str]


# Reason codes for evidence gaps.
REASON_MISSING_INITIAL = "missing_initial"
REASON_UNKNOWN_LIBRARY = "unknown_library"
REASON_MISSING_MATERIAL = "missing_event_material"
REASON_NO_DIGEST_FOR_ALGORITHM = "no_digest_for_algorithm"
REASON_INVALID_DIGEST_LENGTH = "invalid_digest_length"
REASON_CHAIN_BLOCKED = "chain_blocked_by_previous_gap"


@dataclass
class CoordState:
    """Mutable replay state of one ``(library, register)`` chain."""

    coord: Coord
    value: bytes | None
    verifiable: bool = True
    open_gap: GapFinding | None = None
    gap_start_step: int | None = None


class ReplayEngine:
    """Incremental replay engine.

    Typical use is :func:`verify_boot`; the engine is also public for
    callers that want to feed events/checkpoints interactively.
    """

    def __init__(self, boot: BootInput) -> None:
        self.boot = boot
        self.libraries: dict[str, LibrarySpec] = dict(boot.libraries)
        self.states: dict[Coord, CoordState] = {}
        self.gaps: list[GapFinding] = []
        self.event_records: list[EventRecord] = []

        self.normal_event_count = 0
        self.marker_event_count = 0
        self.reset_event_count = 0
        self.signed_reset_events = 0
        self.unsigned_reset_events = 0
        self.reset_targets_applied = 0
        self.unsigned_reset_targets_ignored = 0
        self.ignored_unsigned_resets: list[dict[str, Any]] = []

        for coord, value in boot.initial.items():
            self.states[coord] = CoordState(coord=coord, value=bytes(value), verifiable=True)

        # Resolve checkpoint placement before replaying so position errors
        # are reported up front.
        self._cp_position: dict[int, int] = {}
        self._checkpoints_at: dict[int, list[Checkpoint]] = {}
        self._plan_checkpoints()

    # ------------------------------------------------------------------ plan

    def _plan_checkpoints(self) -> None:
        events = self.boot.events
        n = len(events)
        event_step_by_id = {
            e.id: i + 1 for i, e in enumerate(events) if e.id is not None
        }
        for cp in self.boot.checkpoints:
            if cp.after is not None:
                position = cp.after
                if (
                    not isinstance(position, int)
                    or isinstance(position, bool)
                    or position < 0
                    or position > n
                ):
                    raise BootVerificationError(
                        f"checkpoint {cp.id!r}: after={cp.after!r} is out of range "
                        f"[0, {n}] (number of events)"
                    )
            elif cp.at_event is not None:
                if cp.at_event not in event_step_by_id:
                    known = sorted(event_step_by_id)
                    raise BootVerificationError(
                        f"checkpoint {cp.id!r}: at_event={cp.at_event!r} not found; "
                        f"known event ids: {known}"
                    )
                position = event_step_by_id[cp.at_event]
            else:
                position = n
            self._cp_position[id(cp)] = position
            self._checkpoints_at.setdefault(position, []).append(cp)

    # ----------------------------------------------------------------- state

    def _state(self, coord: Coord) -> CoordState:
        state = self.states.get(coord)
        if state is None:
            state = CoordState(coord=coord, value=None, verifiable=False)
            self.states[coord] = state
            self._open_gap(
                state,
                start_step=0,
                event_id=None,
                reason=REASON_MISSING_INITIAL,
                detail=(
                    f"no initial register value supplied for {coord[0]}:{coord[1]}; "
                    f"the chain cannot start"
                ),
            )
        return state

    def _open_gap(
        self,
        state: CoordState,
        *,
        start_step: int,
        event_id: str | None,
        reason: str,
        detail: str,
    ) -> GapFinding:
        if state.open_gap is not None:
            return state.open_gap
        gap = GapFinding(
            library=state.coord[0],
            register=state.coord[1],
            start_step=start_step,
            reason=reason,
            event_id=event_id,
            detail=detail,
        )
        self.gaps.append(gap)
        state.open_gap = gap
        state.verifiable = False
        state.gap_start_step = start_step
        return gap

    def _close_gap(self, state: CoordState, *, recovered_step: int) -> None:
        gap = state.open_gap
        if gap is None:
            return
        gap.end_step = recovered_step - 1
        gap.recovered_at_step = recovered_step
        state.open_gap = None
        state.gap_start_step = None
        state.verifiable = True

    # ------------------------------------------------------------- digest req

    def _resolve_event_digest(
        self, library: LibrarySpec, event: Event
    ) -> tuple[bytes | None, str | None, str | None]:
        """Return ``(digest, reason, detail)`` for one library/event.

        ``digest`` is ``None`` when the event materials are insufficient for
        this library's algorithm; ``reason`` then explains why.
        """
        payload = event.effective_payload()
        if payload is not None:
            try:
                return library.digest(payload), None, None
            except (ValueError, TypeError) as exc:  # pragma: no cover - alg validated
                return None, REASON_UNKNOWN_LIBRARY, str(exc)

        alg = library.algorithm
        digest = event.digests.get(alg)
        if digest is None:
            # Tolerate keys given under the library name or another casing.
            for key, value in event.digests.items():
                if key == library.name or key.lower() == alg.lower() or key.lower() == library.name.lower():
                    digest = value
                    break
        if digest is None:
            if event.digests:
                available = ", ".join(sorted(event.digests))
                return (
                    None,
                    REASON_NO_DIGEST_FOR_ALGORITHM,
                    f"event retains digests for [{available}] but library "
                    f"{library.name!r} requires algorithm {alg!r} and no raw payload",
                )
            return (
                None,
                REASON_MISSING_MATERIAL,
                "event retains neither raw payload nor any algorithm digest",
            )

        expected_size = hashlib.new(alg).digest_size
        if len(digest) != expected_size:
            return (
                None,
                REASON_INVALID_DIGEST_LENGTH,
                f"retained {alg} digest is {len(digest)} bytes, expected {expected_size}",
            )
        return bytes(digest), None, None

    # ---------------------------------------------------------------- events

    def apply_event(self, event: Event, step: int) -> EventRecord:
        record = EventRecord(
            step=step, event_id=event.id, kind=event.kind, note=event.note
        )
        if event.kind == EventKind.MARKER:
            self.marker_event_count += 1
            record.effects.append(
                EffectRecord(
                    step=step,
                    event_id=event.id,
                    library=None,
                    register=None,
                    status=EffectStatus.MARKER_ONLY,
                    detail="marker-class event is retained in the record only; "
                    "no register extension",
                )
            )
        elif event.kind == EventKind.RESET:
            self.reset_event_count += 1
            self._apply_reset(event, step, record)
        else:
            self.normal_event_count += 1
            self._apply_normal(event, step, record)
        self.event_records.append(record)
        return record

    def _apply_normal(self, event: Event, step: int, record: EventRecord) -> None:
        registers = event.target_registers()
        if not registers:
            raise BootVerificationError(
                f"event step {step} (id={event.id!r}): normal event requires "
                f"'register' or 'registers'"
            )
        if not event.libraries:
            raise BootVerificationError(
                f"event step {step} (id={event.id!r}): normal event lists no "
                f"digest libraries"
            )

        for library_name in event.libraries:
            library = self.libraries.get(library_name)
            for register in registers:
                coord: Coord = (library_name, register)

                if library is None:
                    # Attribute the failure to the event step itself: the
                    # library (and therefore its hash algorithm) is absent.
                    # Do not pre-open a missing-initial gap at step 0 here.
                    state = self.states.get(coord)
                    if state is None:
                        state = CoordState(coord=coord, value=None, verifiable=True)
                        self.states[coord] = state
                    detail = (
                        f"event lists unknown digest library {library_name!r}; "
                        f"declared libraries: {sorted(self.libraries)}"
                    )
                    if state.verifiable:
                        self._open_gap(
                            state,
                            start_step=step,
                            event_id=event.id,
                            reason=REASON_UNKNOWN_LIBRARY,
                            detail=detail,
                        )
                        record.effects.append(
                            EffectRecord(
                                step=step,
                                event_id=event.id,
                                library=library_name,
                                register=register,
                                status=EffectStatus.MISSING_MATERIAL,
                                reason=REASON_UNKNOWN_LIBRARY,
                                detail=detail,
                            )
                        )
                    else:
                        record.effects.append(self._blocked_effect(step, event, state))
                    continue

                state = self._state(coord)

                if not state.verifiable:
                    record.effects.append(self._blocked_effect(step, event, state))
                    continue

                event_digest, reason, detail = self._resolve_event_digest(library, event)
                if event_digest is None:
                    assert reason is not None
                    self._open_gap(
                        state,
                        start_step=step,
                        event_id=event.id,
                        reason=reason,
                        detail=detail or reason,
                    )
                    record.effects.append(
                        EffectRecord(
                            step=step,
                            event_id=event.id,
                            library=library_name,
                            register=register,
                            status=EffectStatus.MISSING_MATERIAL,
                            algorithm=library.algorithm,
                            reason=reason,
                            detail=detail,
                        )
                    )
                    continue

                assert state.value is not None
                before = state.value
                after = library.digest(before + event_digest)
                state.value = after
                record.effects.append(
                    EffectRecord(
                        step=step,
                        event_id=event.id,
                        library=library_name,
                        register=register,
                        status=EffectStatus.EXTENDED,
                        algorithm=library.algorithm,
                        event_digest=to_hex(event_digest),
                        before=to_hex(before),
                        after=to_hex(after),
                    )
                )

    def _blocked_effect(
        self, step: int, event: Event, state: CoordState
    ) -> EffectRecord:
        gap = state.open_gap
        reason = gap.reason if gap is not None else REASON_CHAIN_BLOCKED
        start = gap.start_step if gap is not None else state.gap_start_step
        return EffectRecord(
            step=step,
            event_id=event.id,
            library=state.coord[0],
            register=state.coord[1],
            status=EffectStatus.BLOCKED_BY_GAP,
            reason=reason,
            detail=(
                f"chain for {state.coord[0]}:{state.coord[1]} has been unverifiable "
                f"since step {start}; this extension cannot be replayed until a signed "
                f"partial reset reinitializes the coordinate"
            ),
        )

    def _reset_targets(self, event: Event) -> list[tuple[Coord, bytes]]:
        if event.reset_values:
            return [(coord, value) for coord, value in event.reset_values.items()]
        registers = event.target_registers()
        if event.new_initial is None:
            raise BootVerificationError(
                f"reset event (id={event.id!r}): provide 'values' coordinate map or "
                f"'register'+'libraries'+'new_initial'"
            )
        if not event.libraries:
            raise BootVerificationError(
                f"reset event (id={event.id!r}): shorthand reset requires 'libraries'"
            )
        return [
            ((library_name, register), bytes(event.new_initial))
            for library_name in event.libraries
            for register in registers
        ]

    def _apply_reset(
        self, event: Event, step: int, record: EventRecord
    ) -> None:
        targets = self._reset_targets(event)
        if event.signed:
            self.signed_reset_events += 1
        else:
            self.unsigned_reset_events += 1
            self.ignored_unsigned_resets.append(
                {"step": step, "event_id": event.id, "targets": [
                    f"{coord[0]}:{coord[1]}" for coord, _ in targets
                ]}
            )

        for coord, new_initial in targets:
            state = self._state(coord)
            if event.signed:
                state.value = bytes(new_initial)
                state.verifiable = True
                self._close_gap(state, recovered_step=step)
                self.reset_targets_applied += 1
                record.effects.append(
                    EffectRecord(
                        step=step,
                        event_id=event.id,
                        library=coord[0],
                        register=coord[1],
                        status=EffectStatus.RESET_APPLIED,
                        after=to_hex(new_initial),
                        detail="signed partial reset: coordinate continues from the "
                        "attested new initial value",
                    )
                )
            else:
                self.unsigned_reset_targets_ignored += 1
                record.effects.append(
                    EffectRecord(
                        step=step,
                        event_id=event.id,
                        library=coord[0],
                        register=coord[1],
                        status=EffectStatus.RESET_IGNORED_UNSIGNED,
                        reason="unsigned_reset",
                        detail="reset carries no sign-off status; its new initial "
                        "value is not trusted and the existing chain continues",
                    )
                )

    # ------------------------------------------------------------- checkpoints

    def evaluate_checkpoint(self, cp: Checkpoint) -> CheckpointResult:
        position = self._cp_position.get(id(cp))
        if position is None:  # pragma: no cover - always planned
            position = len(self.boot.events)

        claims: list[CoordinateResult] = []
        snapshot_gaps: list[GapFinding] = []
        has_mismatch = False
        has_insufficient = False

        for coord, expected in cp.values.items():
            state = self._state(coord)
            if state.verifiable and state.value is not None:
                computed = state.value
                if computed == expected:
                    claims.append(
                        CoordinateResult(
                            library=coord[0],
                            register=coord[1],
                            status=Verdict.MATCH,
                            expected=to_hex(expected),
                            computed=to_hex(computed),
                        )
                    )
                else:
                    has_mismatch = True
                    claims.append(
                        CoordinateResult(
                            library=coord[0],
                            register=coord[1],
                            status=Verdict.MISMATCH,
                            expected=to_hex(expected),
                            computed=to_hex(computed),
                            detail="replayed register value differs from the "
                            "checkpoint claim",
                        )
                    )
            else:
                has_insufficient = True
                gap = state.open_gap
                if gap is not None:
                    snapshot_gaps.append(dataclasses.replace(gap))
                    gap_start = gap.start_step
                    reasons = [gap.reason]
                    detail = gap.detail
                else:  # pragma: no cover - _state always opens a gap
                    gap_start = state.gap_start_step
                    reasons = [REASON_CHAIN_BLOCKED]
                    detail = "coordinate chain is not verifiable"
                claims.append(
                    CoordinateResult(
                        library=coord[0],
                        register=coord[1],
                        status=Verdict.INSUFFICIENT_EVIDENCE,
                        expected=to_hex(expected),
                        computed=None,
                        gap_start_step=gap_start,
                        reasons=reasons,
                        detail=detail,
                    )
                )

        # Priority: an explicit contradiction is definitive even when another
        # claimed coordinate lacks material; per-claim results retain the
        # insufficient-evidence detail.
        if has_mismatch:
            verdict = Verdict.MISMATCH
        elif has_insufficient:
            verdict = Verdict.INSUFFICIENT_EVIDENCE
        else:
            verdict = Verdict.MATCH

        return CheckpointResult(
            id=cp.id,
            after=position,
            signed=cp.signed,
            verdict=verdict,
            claims=claims,
            gaps=snapshot_gaps,
            note=cp.note,
        )

    # ------------------------------------------------------------------- run

    def run(self) -> VerificationReport:
        cp_results_by_id: dict[int, CheckpointResult] = {}
        n = len(self.boot.events)

        for step, event in enumerate(self.boot.events, start=1):
            for cp in self._checkpoints_at.get(step - 1, ()):
                cp_results_by_id[id(cp)] = self.evaluate_checkpoint(cp)
            self.apply_event(event, step)

        for cp in self._checkpoints_at.get(n, ()):
            cp_results_by_id[id(cp)] = self.evaluate_checkpoint(cp)

        # Preserve the checkpoint order supplied by the caller.
        checkpoint_results = [cp_results_by_id[id(cp)] for cp in self.boot.checkpoints]
        return self._build_report(checkpoint_results)

    def _build_report(
        self, checkpoint_results: list[CheckpointResult]
    ) -> VerificationReport:
        verdict_counts = {
            Verdict.MATCH: 0,
            Verdict.MISMATCH: 0,
            Verdict.INSUFFICIENT_EVIDENCE: 0,
        }
        for cp_result in checkpoint_results:
            verdict_counts[cp_result.verdict] += 1

        coordinate_states: list[dict[str, Any]] = []
        for coord in sorted(self.states, key=lambda c: (c[0], c[1])):
            state = self.states[coord]
            coordinate_states.append(
                {
                    "library": coord[0],
                    "register": coord[1],
                    "coordinate": f"{coord[0]}:{coord[1]}",
                    "value": to_hex(state.value),
                    "verifiable": state.verifiable,
                    "gap_start_step": (
                        state.open_gap.start_step if state.open_gap else None
                    ),
                }
            )

        summary = {
            "boot_id": self.boot.boot_id,
            "event_count": len(self.boot.events),
            "normal_event_count": self.normal_event_count,
            "marker_event_count": self.marker_event_count,
            "reset_event_count": self.reset_event_count,
            "signed_reset_events": self.signed_reset_events,
            "unsigned_reset_events_ignored": self.unsigned_reset_events,
            "reset_targets_applied": self.reset_targets_applied,
            "unsigned_reset_targets_ignored": self.unsigned_reset_targets_ignored,
            "checkpoint_count": len(self.boot.checkpoints),
            "verdict_counts": verdict_counts,
            "gap_segment_count": len(self.gaps),
            "gap_coordinate_count": len({(g.library, g.register) for g in self.gaps}),
            "ignored_unsigned_resets": list(self.ignored_unsigned_resets),
        }

        return VerificationReport(
            boot_id=self.boot.boot_id,
            event_count=len(self.boot.events),
            checkpoint_count=len(self.boot.checkpoints),
            checkpoint_results=checkpoint_results,
            gaps=list(self.gaps),
            event_records=list(self.event_records),
            coordinate_states=coordinate_states,
            summary=summary,
        )


def verify_boot(boot: BootInput | dict[str, Any]) -> VerificationReport:
    """Verify one cold-boot measurement.

    Parameters
    ----------
    boot:
        A :class:`BootInput` instance or a JSON-like dict with keys
        ``libraries``, ``initial``, ``events``, ``checkpoints`` (see README).

    Returns
    -------
    VerificationReport
        Checkpoint verdicts, per-coordinate gap findings, full event record
        and final coordinate states.
    """
    if isinstance(boot, BootInput):
        boot_input = boot
    elif isinstance(boot, dict):
        boot_input = BootInput.from_dict(boot)
    else:
        raise BootVerificationError(
            f"verify_boot expects BootInput or dict, got {type(boot).__name__}"
        )
    return ReplayEngine(boot_input).run()


def verify_boot_batch(boots: list[BootInput | dict[str, Any]]) -> list[VerificationReport]:
    """Verify several cold-boot records independently (one report per boot)."""
    return [verify_boot(boot) for boot in boots]
