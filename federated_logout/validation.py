"""Defensive validation of receipt events.

The coordinator only implements the defensive judgments required by the
task: strict correlation keys, completeness/validity flags and evidence
strength.  It never generates or processes any attack payload.
"""

from __future__ import annotations

from typing import Callable, Optional

from .enums import ReceiptKind, ReceiptOutcome
from .model import Receipt

SETTLEMENT_KINDS = frozenset(
    {ReceiptKind.COMPLETE_RECEIPT, ReceiptKind.FOREGROUND_CONFIRM}
)

ReceiptVerifier = Callable[[Receipt], bool]


def validate_receipt(receipt: Receipt) -> Optional[ReceiptOutcome]:
    """Return a rejection outcome if the receipt is structurally unacceptable.

    Returns ``None`` when the event passes the coordinator's local checks.
    The transport-level validity verdict is the ``valid`` field (plus an
    optional injected verifier used by :class:`LogoutCoordinator`).
    """

    if not isinstance(receipt, Receipt):
        return ReceiptOutcome.REJECTED_CORRELATION

    if not receipt.receipt_id or not receipt.sso_session_id or not receipt.leaf_session_id:
        return ReceiptOutcome.REJECTED_CORRELATION

    try:
        kind = ReceiptKind(receipt.kind)
    except ValueError:
        return ReceiptOutcome.REJECTED_CORRELATION

    if not receipt.valid:
        return ReceiptOutcome.REJECTED_INVALID

    # A settlement-grade event claims to be a complete receipt.  A weak
    # delivery ack may be complete as an ack but stays weak by kind.
    if kind in SETTLEMENT_KINDS and not receipt.complete:
        return ReceiptOutcome.REJECTED_INCOMPLETE

    return None


def default_verifier(receipt: Receipt) -> bool:
    """Default transport verifier: trust the supplied validity flag.

    Real deployments inject a verifier that checks e.g. a signature or a
    MAC over the receipt; the offline synthetic suite uses this default.
    """

    return bool(receipt.valid)
