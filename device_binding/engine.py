"""Event-sourced binding engine for a shared reader device.

Public entry point: :class:`BindingEngine`.

The engine consumes :class:`~device_binding.model.DeviceEvent` objects that may
arrive out of order and may be re-delivered.  Each event carries a logical
``seq``; the engine only advances across *contiguous* history starting at 0 and
buffers anything beyond a gap.  State is a pure function of the applied prefix,
so a snapshot at any ``seq`` is simply a replay of that prefix.

Invariants
----------
* A live binding keeps serving sessions until a RELEASE receipt takes effect.
* Once a RELEASE takes effect the device has no binding: sessions are refused
  until *both* receipts (RELEASE + ACCEPTANCE) of the **same transfer request**
  and the **same device registration generation** are counted; then the binding
  moves to the receiving team.
* A receipt is counted only for the generation it names; a receipt from an old
  registration can never combine with a newer request.  Each such rejection is
  recorded as a :class:`ReceiptVerdict` so late confirmations are explainable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

from .model import (
    Binding,
    BindingStatus,
    DenialReason,
    DeviceEvent,
    EvaluateResult,
    EventKind,
    ReceiptKind,
    ReceiptResult,
    TransferState,
)

__all__ = [
    "BindingEngine",
    "ReceiptVerdict",
    "SubmitResult",
    "EventRejected",
    "IncompleteHistory",
    "UnknownDevice",
]


class EventRejected(ValueError):
    """Raised when an event contradicts history (e.g. seq reuse)."""


class IncompleteHistory(LookupError):
    """Raised when a snapshot is requested across a gap in the stream."""

    def __init__(self, missing: List[int]) -> None:
        self.missing = missing
        super().__init__(f"event stream is missing seq(s): {missing}")


class UnknownDevice(KeyError):
    """Raised when querying a device that has no events in the stream."""


# --------------------------------------------------------------------------
# Diagnostic records
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ReceiptVerdict:
    """How one delivery of a confirmation receipt was treated during replay.

    A receipt may be delivered more than once; :meth:`BindingEngine.explain_receipt`
    returns a verdict per delivery so a late/old confirmation can be traced.
    """

    receipt_id: str
    request_id: str
    kind: ReceiptKind
    seq: int
    device_id: str
    generation: int
    epoch: int
    counted: bool
    activated: bool
    reason: Optional[DenialReason]
    detail: str


@dataclass(frozen=True)
class SubmitResult:
    """What happened to an event handed to :meth:`BindingEngine.submit`."""

    event_id: str
    seq: int
    accepted: bool
    applied: bool
    buffered: bool
    duplicate: bool
    reason: Optional[DenialReason]
    verdict: Optional[ReceiptVerdict]
    detail: str


# --------------------------------------------------------------------------
# Internal mutable state, rebuilt from scratch from an event prefix
# --------------------------------------------------------------------------


@dataclass
class _Request:
    request_id: str
    from_team: str
    to_team: str
    generation: int
    created_seq: int
    status: TransferState = TransferState.OPEN
    receipts: Dict[ReceiptKind, ReceiptVerdict] = field(default_factory=dict)
    attempts: Dict[ReceiptKind, List[ReceiptVerdict]] = field(default_factory=dict)
    released: bool = False
    completed_seq: Optional[int] = None
    cancelled_seq: Optional[int] = None
    epoch: int = 0  # bumped on reopen; pre-withdrawal receipts never survive


@dataclass
class _Device:
    device_id: str
    registration_generation: int = -1
    binding: Optional[Binding] = None
    requests: Dict[str, _Request] = field(default_factory=dict)
    order: List[str] = field(default_factory=list)

    def request(self, request_id: str) -> Optional[_Request]:
        return self.requests.get(request_id)

    def requests_at(self, generation: int) -> List[_Request]:
        return [self.requests[rid] for rid in self.order if self.requests[rid].generation == generation]


class _World:
    """Result of replaying a prefix of the stream."""

    def __init__(self) -> None:
        self.devices: Dict[str, _Device] = {}
        self.receipt_verdicts: Dict[str, List[ReceiptVerdict]] = {}
        self.applied_seq: List[int] = []

    def device(self, device_id: str) -> _Device:
        dev = self.devices.get(device_id)
        if dev is None:
            dev = _Device(device_id)
            self.devices[device_id] = dev
        return dev


# --------------------------------------------------------------------------
# Engine
# --------------------------------------------------------------------------


class BindingEngine:
    """Tracks reader-device bindings across teams from an unordered stream."""

    def __init__(self) -> None:
        self._events: Dict[int, DeviceEvent] = {}
        self._event_ids: Dict[str, int] = {}
        self._cache: Dict[Optional[int], _World] = {}

    # -- ingestion ---------------------------------------------------------

    def submit(self, event: DeviceEvent) -> SubmitResult:
        """Buffer one event and apply whatever contiguous history is ready."""
        if not isinstance(event, DeviceEvent):
            raise TypeError("submit() expects a DeviceEvent")

        if event.event_id in self._event_ids:
            known_seq = self._event_ids[event.event_id]
            return SubmitResult(
                event_id=event.event_id,
                seq=known_seq,
                accepted=False,
                applied=False,
                buffered=False,
                duplicate=True,
                reason=DenialReason.DUPLICATE_EVENT,
                verdict=None,
                detail=f"事件 {event.event_id} 已存在（seq={known_seq}），按重送忽略",
            )

        existing = self._events.get(event.seq)
        if existing is not None:
            raise EventRejected(
                f"seq {event.seq} 已被事件 {existing.event_id} 占用，"
                f"拒绝与之矛盾的事件 {event.event_id}"
            )

        self._events[event.seq] = event
        self._event_ids[event.event_id] = event.seq
        self._cache.clear()

        prefix = self._contiguous_prefix()
        applied = event.seq in prefix
        if not applied:
            return SubmitResult(
                event_id=event.event_id,
                seq=event.seq,
                accepted=True,
                applied=False,
                buffered=True,
                duplicate=False,
                reason=None,
                verdict=None,
                detail=f"事件 {event.event_id} 已缓存，等待缺口补齐：{self.missing_seqs}",
            )

        world = self._replay()
        verdict = None
        if event.kind is EventKind.CONFIRM and event.receipt is not None:
            for v in world.receipt_verdicts.get(event.receipt.receipt_id, []):
                if v.seq == event.seq:
                    verdict = v
                    break

        return SubmitResult(
            event_id=event.event_id,
            seq=event.seq,
            accepted=True,
            applied=True,
            buffered=False,
            duplicate=False,
            reason=verdict.reason if verdict else None,
            verdict=verdict,
            detail=verdict.detail if verdict else "已按序应用",
        )

    def submit_all(self, events: Iterable[DeviceEvent]) -> List[SubmitResult]:
        return [self.submit(e) for e in events]

    # -- stream introspection ---------------------------------------------

    @property
    def applied_seqs(self) -> List[int]:
        return list(self._contiguous_prefix())

    @property
    def buffered_seqs(self) -> List[int]:
        """Seqs received but not yet applicable because of a gap."""
        applied = set(self._contiguous_prefix())
        return sorted(s for s in self._events if s not in applied)

    @property
    def missing_seqs(self) -> List[int]:
        """Seqs that were never received below the highest seq seen.

        These are precisely the holes that stall buffered events.  A seq that
        was received but is stuck behind a hole appears in ``buffered_seqs``
        instead, never here.
        """
        if not self._events:
            return []
        return [s for s in range(0, max(self._events) + 1) if s not in self._events]

    def applied_event_ids(self) -> List[str]:
        prefix = self._contiguous_prefix()
        return [self._events[s].event_id for s in prefix]

    # -- queries -----------------------------------------------------------

    def evaluate_session(self, device_id: str, at_seq: Optional[int] = None) -> EvaluateResult:
        """Answer whether a session may start, and under which era generation."""
        world = self._world_for(at_seq)
        dev = world.devices.get(device_id)
        if dev is None:
            raise UnknownDevice(device_id)
        return self._decide(dev)

    def snapshot(self, device_id: str, at_seq: Optional[int] = None) -> BindingStatus:
        """Reconstruct the binding view of one device at a point in the stream."""
        world = self._world_for(at_seq)
        dev = world.devices.get(device_id)
        if dev is None:
            raise UnknownDevice(device_id)
        decision = self._decide(dev)
        pending = tuple(
            rid
            for rid in dev.order
            if dev.requests[rid].status in (TransferState.OPEN, TransferState.REOPENED)
        )
        return BindingStatus(
            device_id=device_id,
            at_seq=at_seq,
            current_binding=dev.binding,
            allow_session=decision.allowed,
            era_generation=decision.era_generation,
            registration_generation=dev.registration_generation,
            pending_requests=pending,
            latest_decision=decision,
        )

    def binding(self, device_id: str, at_seq: Optional[int] = None) -> Optional[Binding]:
        world = self._world_for(at_seq)
        dev = world.devices.get(device_id)
        if dev is None:
            raise UnknownDevice(device_id)
        return dev.binding

    def request_status(self, device_id: str, request_id: str, at_seq: Optional[int] = None) -> TransferState:
        world = self._world_for(at_seq)
        dev = world.devices.get(device_id)
        if dev is None:
            raise UnknownDevice(device_id)
        req = dev.request(request_id)
        if req is None:
            raise KeyError(request_id)
        return req.status

    def explain_receipt(self, receipt_id: str, at_seq: Optional[int] = None) -> List[ReceiptVerdict]:
        """Return every delivery verdict recorded for ``receipt_id``.

        This answers "why did this late confirmation not activate the new
        team?": each verdict carries ``counted``/``activated`` plus a
        machine-readable ``reason`` and a human detail string.
        """
        world = self._world_for(at_seq)
        return list(world.receipt_verdicts.get(receipt_id, []))

    def request_attempts(self, device_id: str, request_id: str,
                         at_seq: Optional[int] = None) -> Dict[ReceiptKind, List[ReceiptVerdict]]:
        """Every receipt delivery attempted against one request, by kind."""
        world = self._world_for(at_seq)
        dev = world.devices.get(device_id)
        if dev is None:
            raise UnknownDevice(device_id)
        req = dev.request(request_id)
        if req is None:
            raise KeyError(request_id)
        return {k: list(v) for k, v in req.attempts.items()}

    # -- replay ------------------------------------------------------------

    def _world_for(self, at_seq: Optional[int]) -> _World:
        if at_seq is None:
            return self._replay()
        if not isinstance(at_seq, int) or at_seq < 0:
            raise ValueError("at_seq must be a non-negative integer")
        cached = self._cache.get(at_seq)
        if cached is not None:
            return cached
        if at_seq not in self._events:
            raise IncompleteHistory([at_seq])
        if at_seq >= len(self._contiguous_prefix()):
            # The event exists but sits beyond a hole: its prefix is unknown.
            # Report only the true holes (never received); received events that
            # are merely stuck behind a hole are not the actionable gap.
            raise IncompleteHistory([s for s in range(0, at_seq) if s not in self._events])
        world = self._replay(upto=at_seq)
        self._cache[at_seq] = world
        return world

    def _contiguous_prefix(self) -> List[int]:
        out: List[int] = []
        seq = 0
        while seq in self._events:
            out.append(seq)
            seq += 1
        return out

    def _replay(self, upto: Optional[int] = None) -> _World:
        key = None if upto is None else upto
        if key in self._cache:
            return self._cache[key]
        prefix = self._contiguous_prefix()
        if upto is not None:
            prefix = [s for s in prefix if s <= upto]
        world = _World()
        for seq in prefix:
            self._apply(world, self._events[seq])
            world.applied_seq.append(seq)
        self._cache[key] = world
        return world

    # -- transition logic --------------------------------------------------

    def _apply(self, world: _World, ev: DeviceEvent) -> None:
        dev = world.device(ev.device_id)

        if ev.kind is EventKind.REGISTER:
            self._apply_register(dev, ev)
        elif ev.kind is EventKind.REQUEST:
            self._apply_request(dev, ev)
        elif ev.kind is EventKind.CONFIRM:
            self._apply_confirm(world, dev, ev)
        elif ev.kind is EventKind.CANCEL:
            self._apply_cancel(dev, ev)
        elif ev.kind is EventKind.REOPEN:
            self._apply_reopen(dev, ev)

    def _apply_register(self, dev: _Device, ev: DeviceEvent) -> None:
        # Only a strictly newer generation changes identity; a stale (logical
        # or duplicate) registration for an older identity is ignored.  A live
        # binding deliberately survives re-registration: the holding team keeps
        # the device until its release takes effect.
        if ev.generation > dev.registration_generation:
            dev.registration_generation = ev.generation

    def _apply_request(self, dev: _Device, ev: DeviceEvent) -> None:
        rid = ev.request_id or ""
        if rid in dev.requests:
            return  # first definition in logical order wins
        dev.requests[rid] = _Request(
            request_id=rid,
            from_team=ev.from_team or "",
            to_team=ev.to_team or "",
            generation=ev.generation,
            created_seq=ev.seq,
        )
        dev.order.append(rid)

    def _apply_confirm(self, world: _World, dev: _Device, ev: DeviceEvent) -> None:
        receipt = ev.receipt
        assert receipt is not None  # guaranteed by DeviceEvent validation

        req = dev.requests.get(receipt.request_id)
        verdict = self._judge(dev, req, ev, receipt)
        world.receipt_verdicts.setdefault(receipt.receipt_id, []).append(verdict)
        if req is not None:
            req.attempts.setdefault(receipt.kind, []).append(verdict)
        if not verdict.counted or req is None:
            return

        req.receipts[receipt.kind] = verdict

        if receipt.kind is ReceiptKind.RELEASE:
            if dev.binding is not None and dev.binding.team == req.from_team:
                # Release takes effect: the old era stops serving sessions.
                dev.binding = None
            req.released = True

        self._maybe_activate(world, dev, req, ev, receipt)

    def _apply_cancel(self, dev: _Device, ev: DeviceEvent) -> None:
        req = dev.requests.get(ev.request_id or "")
        if req is None:
            return
        if req.status not in (TransferState.OPEN, TransferState.REOPENED):
            return
        if req.released:
            # Past the point of no return: the device already left the team.
            return
        req.status = TransferState.CANCELLED
        req.cancelled_seq = ev.seq
        req.receipts.clear()

    def _apply_reopen(self, dev: _Device, ev: DeviceEvent) -> None:
        req = dev.requests.get(ev.request_id or "")
        if req is None or req.status is not TransferState.CANCELLED:
            return
        req.status = TransferState.REOPENED
        req.cancelled_seq = None
        req.epoch += 1
        req.receipts.clear()  # withdrawal cancels consent; fresh receipts needed

    # -- judgement ---------------------------------------------------------

    def _judge(
        self,
        dev: _Device,
        req: Optional[_Request],
        ev: DeviceEvent,
        receipt: ReceiptResult,
    ) -> ReceiptVerdict:
        def make(counted: bool, reason: Optional[DenialReason], detail: str,
                 activated: bool = False, epoch: int = 0) -> ReceiptVerdict:
            return ReceiptVerdict(
                receipt_id=receipt.receipt_id,
                request_id=receipt.request_id,
                kind=receipt.kind,
                seq=ev.seq,
                device_id=ev.device_id,
                generation=ev.generation,
                epoch=epoch,
                counted=counted,
                activated=activated,
                reason=reason,
                detail=detail,
            )

        epoch = req.epoch if req is not None else 0

        if not receipt.verified:
            return make(False, DenialReason.RECEIPT_UNVERIFIED,
                        "该回执单独验签未通过，不能计入", epoch=epoch)
        if receipt.registration.device_id != ev.device_id:
            return make(False, DenialReason.RECEIPT_REGISTRATION_MISMATCH,
                        "回执中的设备与事件设备不一致", epoch=epoch)
        if req is None:
            return make(False, DenialReason.UNKNOWN_REQUEST,
                        f"回执指向的申请 {receipt.request_id} 不存在", epoch=epoch)
        if receipt.registration.generation != req.generation:
            return make(False, DenialReason.RECEIPT_REGISTRATION_MISMATCH,
                        f"回执登记代数 {receipt.registration.generation} "
                        f"与申请代数 {req.generation} 不一致", epoch=epoch)
        if req.status is TransferState.CANCELLED:
            return make(False, DenialReason.REQUEST_CANCELLED,
                        "申请已取消，回执不再计入", epoch=epoch)
        if req.status is TransferState.COMPLETED:
            return make(False, DenialReason.REQUEST_COMPLETED,
                        "申请已完成，回执属于重复或过期", epoch=epoch)
        if req.generation != dev.registration_generation:
            return make(False, DenialReason.REGISTRATION_MISMATCH,
                        f"设备已重新登记为代数 {dev.registration_generation}，"
                        f"属于代数 {req.generation} 的旧回执不能计入当前申请", epoch=epoch)
        prior = req.receipts.get(receipt.kind)
        if prior is not None:
            if prior.receipt_id == receipt.receipt_id:
                return make(False, DenialReason.DUPLICATE_RECEIPT,
                            "该回执已计入过（重送）", epoch=epoch)
            return make(False, DenialReason.SUPERSEDED_RECEIPT,
                        f"该类确认已由回执 {prior.receipt_id} 计入，"
                        "后续回执不再改变结果", epoch=epoch)
        if receipt.kind is ReceiptKind.RELEASE and dev.binding is not None \
                and dev.binding.team != req.from_team:
            return make(False, DenialReason.BINDING_CONFLICT,
                        f"释放回执来自班组 {req.from_team}，"
                        f"但设备当前绑定在班组 {dev.binding.team}，不能释放他人的绑定",
                        epoch=epoch)
        return make(True, None, "回执已计入", epoch=epoch)

    def _maybe_activate(
        self,
        world: _World,
        dev: _Device,
        req: _Request,
        ev: DeviceEvent,
        receipt: ReceiptResult,
    ) -> None:
        if req.status not in (TransferState.OPEN, TransferState.REOPENED):
            return
        if ReceiptKind.RELEASE not in req.receipts or ReceiptKind.ACCEPTANCE not in req.receipts:
            return
        if req.generation != dev.registration_generation:
            return
        if dev.binding is not None:
            # Another binding still owns the device; activation stays pending.
            return

        dev.binding = Binding(device_id=dev.device_id, generation=req.generation, team=req.to_team)
        req.status = TransferState.COMPLETED
        req.completed_seq = ev.seq

        prior = req.receipts[receipt.kind]
        closed = ReceiptVerdict(
            receipt_id=prior.receipt_id,
            request_id=prior.request_id,
            kind=prior.kind,
            seq=prior.seq,
            device_id=prior.device_id,
            generation=prior.generation,
            epoch=prior.epoch,
            counted=True,
            activated=True,
            reason=None,
            detail="回执已计入；两类确认齐全，绑定转给新班组",
        )
        req.receipts[receipt.kind] = closed
        deliveries = world.receipt_verdicts.get(receipt.receipt_id, [])
        for i in range(len(deliveries) - 1, -1, -1):
            if deliveries[i].seq == ev.seq:
                deliveries[i] = closed
                break

    # -- decision ----------------------------------------------------------

    def _decide(self, dev: _Device) -> EvaluateResult:
        if dev.binding is not None:
            return EvaluateResult(
                allowed=True,
                reason=None,
                team=dev.binding.team,
                era_generation=dev.binding.generation,
            )

        req = self._relevant_request(dev)
        if req is None:
            return EvaluateResult(False, DenialReason.NO_ACTIVE_REQUEST)

        if req.status is TransferState.CANCELLED:
            return EvaluateResult(False, DenialReason.TRANSFER_CANCELLED,
                                  era_generation=req.generation)
        if req.status is TransferState.COMPLETED:
            # Completed but unbound is inconsistent; refuse rather than guess.
            return EvaluateResult(False, DenialReason.ALREADY_COMPLETED,
                                  era_generation=req.generation)
        if req.generation != dev.registration_generation:
            return EvaluateResult(False, DenialReason.REGISTRATION_MISMATCH,
                                  era_generation=req.generation)

        for kind in (ReceiptKind.RELEASE, ReceiptKind.ACCEPTANCE):
            if kind not in req.receipts:
                return EvaluateResult(False, self._missing_reason(req, kind),
                                      era_generation=req.generation)

        # Both counted yet still unbound: a foreign live binding blocked it.
        return EvaluateResult(False, DenialReason.BINDING_CONFLICT,
                              era_generation=req.generation)

    def _relevant_request(self, dev: _Device) -> Optional[_Request]:
        if not dev.order:
            return None
        at_gen = dev.requests_at(dev.registration_generation)
        pool = at_gen if at_gen else [dev.requests[rid] for rid in dev.order]
        return max(pool, key=lambda r: r.created_seq)

    @staticmethod
    def _missing_reason(req: _Request, kind: ReceiptKind) -> DenialReason:
        attempts = req.attempts.get(kind, [])
        if not attempts:
            return DenialReason.MISSING_RECEIPT
        # Surface the most specific rejection seen for the missing kind, so the
        # session refusal explains the late/old confirmation.
        for reason in (
            DenialReason.RECEIPT_UNVERIFIED,
            DenialReason.RECEIPT_REGISTRATION_MISMATCH,
            DenialReason.REGISTRATION_MISMATCH,
            DenialReason.REQUEST_CANCELLED,
            DenialReason.REQUEST_COMPLETED,
            DenialReason.BINDING_CONFLICT,
        ):
            if any(a.reason is reason for a in attempts):
                return reason
        return DenialReason.MISSING_RECEIPT
