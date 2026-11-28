"""Typed event model for the recovery-adjudication offline log.

Every event carries ``ts`` (event time) and ``seq`` (a monotonic log sequence
number used to break ties when several events share the same ``ts``). Events
may be fed to the adjudicator in any delivery order; replay re-sorts them by
``(ts, seq)``.

Time values only need to support ordering and addition against the
revocable-period type; integer/float timestamps and ``datetime``/``timedelta``
both work.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Sequence


@dataclass(frozen=True)
class RecoveryRequested:
    """An authenticated account-recovery request was opened.

    ``request_domain`` is the domain the request claims; freeze receipts for
    this order must originate from the same domain.
    ``identities`` are the identities associated at request time and seed the
    freeze scope (the scope may grow via linkage events while the order is
    open).
    """

    order_id: str
    account_id: str
    request_domain: str
    identities: Sequence[str]
    ts: Any
    seq: int = 0
    revocable_period: Any = None
    """Optional per-order override of the global revocable period."""


@dataclass(frozen=True)
class FreezeReceiptRecorded:
    """A service reports that an identity was frozen for an order."""

    order_id: str
    identity_id: str
    issuer_domain: str
    start_ts: Any
    end_ts: Any
    ts: Any
    seq: int = 0


@dataclass(frozen=True)
class RecoveryRevoked:
    """A revocation was observed for an order."""

    order_id: str
    ts: Any
    seq: int = 0


@dataclass(frozen=True)
class IdentityLinked:
    """An identity became associated with an account (migration / re-binding)."""

    account_id: str
    identity_id: str
    ts: Any
    seq: int = 0


@dataclass(frozen=True)
class IdentityUnlinked:
    """An identity ceased to be associated with an account.

    The identity stays inside the replay freeze scope (it was associated while
    the order was open) but is removed from the currently-linked set, so later
    link events can re-add it without changing the union scope.
    """

    account_id: str
    identity_id: str
    ts: Any
    seq: int = 0


@dataclass(frozen=True)
class SharedAuthenticator:
    """A static snapshot of authenticators shared across identities.

    Two recovery orders compete when their in-scope identity sets touch any
    shared authenticator.
    """

    authenticator_id: str
    identity_ids: Sequence[str]


@dataclass(frozen=True)
class Anomaly:
    """A defensive check finding; adjudication never throws on bad input."""

    code: str
    message: str
    order_id: Optional[str] = None
    ts: Any = None


@dataclass(frozen=True)
class OrderDecision:
    """Final verdict for one recovery order."""

    order_id: str
    status: str
    earliest_finalizable_ts: Any = None
    not_before_ts: Any = None
    """Max(open time, end of revocable window)."""
    freeze_scope: tuple = field(default_factory=tuple)
    common_windows: tuple = field(default_factory=tuple)
    blocked_reason: Optional[str] = None
    anomalies: tuple = field(default_factory=tuple)


@dataclass(frozen=True)
class CompletionCombo:
    """A set of competing orders that can be finalized together."""

    order_ids: tuple
    """Sorted order ids forming an independent set on the competition graph."""

    finalizable_at_ts: Any
    """Earliest instant the whole combo completes: max of member instants."""

    is_maximal: bool


@dataclass(frozen=True)
class AdjudicationResult:
    decisions: tuple
    combos: tuple
    competition_edges: tuple
    """Pairs ``(order_id_a, order_id_b)`` sharing at least one authenticator."""

    anomalies: tuple
    freeze_scopes: dict
    """order_id -> tuple of every identity associated while the order was open."""
