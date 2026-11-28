"""Offline adjudication for account-recovery propagation.

Public API
----------
:func:`adjudicate`
    End-to-end offline decision over a chronologically unordered event log.
:func:`replay_freeze_scopes`
    Replay raw linkage events and return the freeze scope (every identity ever
    associated while a recovery order was open) per order.
:data:`FINALIZABLE`, :data:`REVOKED`, :data:`BLOCKED`
    Order decision statuses.

Data model (see :mod:`recovery_adjudication.events`):
    :class:`RecoveryRequested`, :class:`FreezeReceiptRecorded`,
    :class:`RecoveryRevoked`, :class:`IdentityLinked`,
    :class:`IdentityUnlinked`, :class:`SharedAuthenticator`.
"""

from .adjudicator import (
    BLOCKED,
    FINALIZABLE,
    REVOKED,
    AdjudicationResult,
    CompletionCombo,
    OrderDecision,
    adjudicate,
)
from .events import (
    FreezeReceiptRecorded,
    IdentityLinked,
    IdentityUnlinked,
    RecoveryRequested,
    RecoveryRevoked,
    SharedAuthenticator,
)
from .replay import ScopeReplay, replay_freeze_scopes

__all__ = [
    "BLOCKED",
    "FINALIZABLE",
    "REVOKED",
    "AdjudicationResult",
    "CompletionCombo",
    "OrderDecision",
    "adjudicate",
    "FreezeReceiptRecorded",
    "IdentityLinked",
    "IdentityUnlinked",
    "RecoveryRequested",
    "RecoveryRevoked",
    "SharedAuthenticator",
    "ScopeReplay",
    "replay_freeze_scopes",
]
