"""Core value objects and event types for the reader-device binding module.

Everything here is a frozen dataclass: events are immutable facts, so the same
stream can be replayed in any arrival order and snapshotted at any point.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

__all__ = [
    "ReceiptKind",
    "TransferState",
    "DenialReason",
    "EventKind",
    "DeviceRegistration",
    "Binding",
    "ReceiptResult",
    "DeviceEvent",
    "EvaluateResult",
    "BindingStatus",
]


class ReceiptKind(str, Enum):
    """The two kinds of per-team confirmation a transfer needs."""

    #: The transferring team ("调出方") confirms it released the device.
    RELEASE = "release"
    #: The receiving team's operator ("新班组操作员") confirms on the device.
    ACCEPTANCE = "acceptance"


class TransferState(str, Enum):
    """Lifecycle state of one transfer request."""

    OPEN = "open"
    CANCELLED = "cancelled"
    REOPENED = "reopened"
    COMPLETED = "completed"


class DenialReason(str, Enum):
    """Machine-readable reasons a session, event, or receipt is refused."""

    # --- session-level reasons -------------------------------------------
    NO_ACTIVE_REQUEST = "no_active_request"
    TRANSFER_CANCELLED = "transfer_cancelled"
    REGISTRATION_MISMATCH = "registration_mismatch"
    RECEIPT_REGISTRATION_MISMATCH = "receipt_registration_mismatch"
    RECEIPT_UNVERIFIED = "receipt_unverified"
    MISSING_RECEIPT = "missing_receipt"
    BINDING_CONFLICT = "binding_conflict"
    ALREADY_COMPLETED = "already_completed"

    # --- event-level reasons ---------------------------------------------
    DUPLICATE_EVENT = "duplicate_event"

    # --- receipt-level reasons -------------------------------------------
    UNKNOWN_REQUEST = "unknown_request"
    REQUEST_CANCELLED = "request_cancelled"
    REQUEST_COMPLETED = "request_completed"
    DUPLICATE_RECEIPT = "duplicate_receipt"
    SUPERSEDED_RECEIPT = "superseded_receipt"


class EventKind(str, Enum):
    """Kinds of events accepted by :class:`device_binding.engine.BindingEngine`."""

    REGISTER = "register"
    REQUEST = "request"
    CONFIRM = "confirm"
    CANCEL = "cancel"
    REOPEN = "reopen"


@dataclass(frozen=True)
class DeviceRegistration:
    """Identify a physical device within one registration generation.

    A device may be re-registered between two transfers, producing a new
    ``generation``.  A receipt is only honoured for the generation it names.
    """

    device_id: str
    generation: int

    def __post_init__(self) -> None:
        if not isinstance(self.device_id, str) or not self.device_id:
            raise ValueError("device_id must be a non-empty string")
        if self.generation < 0:
            raise ValueError("generation must be >= 0")


@dataclass(frozen=True)
class Binding:
    """An effective binding: one team holds a registered device generation."""

    device_id: str
    generation: int
    team: str


@dataclass(frozen=True)
class ReceiptResult:
    """The outcome of individually verifying one confirmation receipt.

    The stream carries the already-verified result; the engine cross-checks
    ``verified`` and records a precise verdict so a late receipt is explainable.
    """

    receipt_id: str
    kind: ReceiptKind
    request_id: str
    operator_id: str
    registration: DeviceRegistration
    verified: bool

    def __post_init__(self) -> None:
        if not self.receipt_id:
            raise ValueError("receipt_id must be a non-empty string")
        if not self.request_id:
            raise ValueError("request_id must be a non-empty string")
        if not self.operator_id:
            raise ValueError("operator_id must be a non-empty string")


@dataclass(frozen=True)
class DeviceEvent:
    """One event in the (out-of-order, re-deliverable) stream.

    ``seq`` is the authoritative *logical* order and is expected to be
    contiguous from 0; a gap stalls later events until it is filled, so no
    event is ever judged against an incomplete prefix of history.
    ``event_id`` identifies the event for de-duplication of re-deliveries.
    """

    seq: int
    event_id: str
    kind: EventKind
    device_id: str
    generation: int
    team: Optional[str] = None
    request_id: Optional[str] = None
    from_team: Optional[str] = None
    to_team: Optional[str] = None
    receipt: Optional[ReceiptResult] = None

    def __post_init__(self) -> None:
        if self.seq < 0:
            raise ValueError("seq must be >= 0")
        if not self.event_id:
            raise ValueError("event_id must be a non-empty string")
        if not self.device_id:
            raise ValueError("device_id must be a non-empty string")
        if self.generation < 0:
            raise ValueError("generation must be >= 0")
        if self.kind is EventKind.REQUEST:
            if not self.request_id or not self.from_team or not self.to_team:
                raise ValueError("request event needs request_id, from_team, to_team")
        if self.kind is EventKind.CONFIRM and self.receipt is None:
            raise ValueError("confirm event needs a receipt")
        if self.kind in (EventKind.CANCEL, EventKind.REOPEN) and not self.request_id:
            raise ValueError(f"{self.kind.value} event needs a request_id")

    @property
    def registration(self) -> DeviceRegistration:
        return DeviceRegistration(self.device_id, self.generation)


@dataclass(frozen=True)
class EvaluateResult:
    """Whether a session may start, and the era (generation) that owns it."""

    allowed: bool
    reason: Optional[DenialReason] = None
    team: Optional[str] = None
    era_generation: Optional[int] = None


@dataclass(frozen=True)
class BindingStatus:
    """A reconstructed view of one device at a point in the event stream.

    ``current_binding`` is the live binding (or ``None`` when the device has
    been released and no new binding has activated).  ``allow_session`` is what
    :meth:`BindingEngine.evaluate_session` answers at snapshot time.
    """

    device_id: str
    at_seq: Optional[int]
    current_binding: Optional[Binding]
    allow_session: bool
    era_generation: Optional[int]
    registration_generation: int
    pending_requests: tuple
    latest_decision: Optional[EvaluateResult]
