"""Reader-device binding module.

A counter reader device can be transferred between teams.  A transfer needs a
release confirmation from the transferring team *and* an on-device acceptance by
the new team's operator.  This package replays an out-of-order, re-deliverable
event stream and answers: what binding is in force, which session era is
allowed, and why a late confirmation did not activate the new team.

See ``README.md`` for the public API and the semantics in full.
"""

from .builder import EventBuilder
from .engine import (
    BindingEngine,
    EventRejected,
    IncompleteHistory,
    ReceiptVerdict,
    SubmitResult,
    UnknownDevice,
)
from .model import (
    Binding,
    BindingStatus,
    DenialReason,
    DeviceEvent,
    DeviceRegistration,
    EvaluateResult,
    EventKind,
    ReceiptKind,
    ReceiptResult,
    TransferState,
)

__all__ = [
    "BindingEngine",
    "EventBuilder",
    "Binding",
    "BindingStatus",
    "DenialReason",
    "DeviceEvent",
    "DeviceRegistration",
    "EvaluateResult",
    "EventKind",
    "ReceiptKind",
    "ReceiptResult",
    "TransferState",
    "ReceiptVerdict",
    "SubmitResult",
    "EventRejected",
    "IncompleteHistory",
    "UnknownDevice",
]

__version__ = "1.0.0"
