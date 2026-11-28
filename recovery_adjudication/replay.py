"""Replay raw linkage events to derive each order's freeze scope.

The freeze scope of an order is the union of every identity that was
associated with the order's account while the order was open:

* identities declared on the request seed the scope at open time;
* ``IdentityLinked`` while the order is open grows the scope;
* ``IdentityUnlinked`` removes the identity from the *current* linkage set but
  never removes it from the accumulated scope union -- it was associated
  during the freeze period and must still be covered;
* events are replayed in ``(ts, seq)`` order regardless of delivery order, so
  a migration during the freeze period cannot shrink the required coverage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .events import (
    Anomaly,
    IdentityLinked,
    IdentityUnlinked,
    RecoveryRequested,
)


@dataclass
class ScopeReplay:
    scopes: dict = field(default_factory=dict)
    """order_id -> tuple of every identity that entered its freeze scope."""

    current_links: dict = field(default_factory=dict)
    """account_id -> set of identities currently associated (account state)."""

    open_orders: dict = field(default_factory=dict)
    """order_id -> RecoveryRequested, orders still open at replay position."""

    trace: tuple = ()
    """Chronological ``(ts, seq, kind, ...)`` description of scope changes."""


def replay_freeze_scopes(events, *, anomalies: Optional[list] = None) -> ScopeReplay:
    """Replay request/linkage events and compute per-order freeze scopes.

    Receipt and revocation events are ignored here; they are adjudicated
    later against the replayed scopes.
    """
    if anomalies is None:
        anomalies = []
    ordered = sorted(events, key=lambda e: (e.ts, e.seq))

    replay = ScopeReplay()
    current_links: dict[str, set[str]] = replay.current_links
    open_orders: dict[str, RecoveryRequested] = replay.open_orders
    scopes: dict[str, list[str]] = replay.scopes  # type: ignore[assignment]
    trace: list = []

    for event in ordered:
        if isinstance(event, RecoveryRequested):
            if event.order_id in scopes:
                anomalies.append(
                    Anomaly(
                        code="duplicate_order",
                        message=(
                            f"order {event.order_id!r} was already opened; "
                            "the later request is ignored"
                        ),
                        order_id=event.order_id,
                        ts=event.ts,
                    )
                )
                continue
            declared = list(dict.fromkeys(event.identities))  # de-dup, keep order
            scopes[event.order_id] = list(declared)
            open_orders[event.order_id] = event
            linked = current_links.setdefault(event.account_id, set())
            missing = [i for i in declared if i not in linked]
            linked.update(declared)
            if missing:
                trace.append((event.ts, event.seq, "seed", event.order_id, tuple(missing)))
            trace.append((event.ts, event.seq, "open", event.order_id, tuple(declared)))

        elif isinstance(event, IdentityLinked):
            linked = current_links.setdefault(event.account_id, set())
            already = event.identity_id in linked
            linked.add(event.identity_id)
            affected = [
                oid
                for oid, req in open_orders.items()
                if req.account_id == event.account_id
            ]
            for oid in affected:
                if event.identity_id not in scopes[oid]:
                    scopes[oid].append(event.identity_id)
            if not already and affected:
                trace.append(
                    (event.ts, event.seq, "link", event.account_id,
                     event.identity_id, tuple(affected))
                )

        elif isinstance(event, IdentityUnlinked):
            linked = current_links.get(event.account_id)
            affected = [
                oid
                for oid, req in open_orders.items()
                if req.account_id == event.account_id
            ]
            if linked and event.identity_id in linked:
                linked.discard(event.identity_id)
                trace.append(
                    (event.ts, event.seq, "unlink", event.account_id,
                     event.identity_id, tuple(affected))
                )
            elif affected:
                anomalies.append(
                    Anomaly(
                        code="unlink_not_linked",
                        message=(
                            f"identity {event.identity_id!r} was not linked to "
                            f"account {event.account_id!r}; unlink ignored"
                        ),
                        ts=event.ts,
                    )
                )
            # Scope union is intentionally untouched: the identity was in range.

    replay.scopes = {oid: tuple(ids) for oid, ids in scopes.items()}  # type: ignore[assignment]
    replay.trace = tuple(trace)
    return replay
