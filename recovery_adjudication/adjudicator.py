"""Offline adjudication of account-recovery orders.

Decision rules (see README for the full rationale):

1. A freeze receipt is accepted only when its ``issuer_domain`` equals the
   requesting order's ``request_domain``. Domain mismatches, antedated
   receipts, malformed intervals and out-of-scope identities are recorded as
   anomalies and never contribute coverage.
2. The required freeze scope is replayed from raw linkage events
   (:mod:`recovery_adjudication.replay`): every identity associated with the
   account while the order is open must have an accepted receipt.
3. All scoped identities must share at least one frozen instant. Each
   identity's receipts are merged into coverage unions; the common window is
   their intersection (half-open intervals).
4. Revocation is judged at *event time*. A revocation dated before the order's
   open time is stale and cannot touch the later order. A revocation after the
   revocable window ``[open, open + period)`` has expired. Only an in-window
   revocation revokes.
5. The earliest finalizable instant is the first common-coverage instant not
   earlier than ``open + revocable_period`` and not later than ``as_of``.
6. Orders touching the same shared authenticator form a competition graph;
   every non-empty independent set of finalizable orders is a combination that
   can be finalized together, with maximal sets flagged.
"""

from __future__ import annotations

from typing import Any, Sequence

from .events import (
    AdjudicationResult,
    Anomaly,
    CompletionCombo,
    FreezeReceiptRecorded,
    OrderDecision,
    RecoveryRequested,
    RecoveryRevoked,
    SharedAuthenticator,
)
from .intervals import earliest_covered_instant, intersection, merge, normalize
from .replay import replay_freeze_scopes

FINALIZABLE = "finalizable"
REVOKED = "revoked"
BLOCKED = "blocked"

# Blocked reasons
REASON_EMPTY_SCOPE = "empty_scope"
REASON_UNCOVERED_IDENTITY = "uncovered_identity"
REASON_NO_COMMON_WINDOW = "no_common_freeze_window"
REASON_NOT_BY_AS_OF = "not_finalizable_by_as_of"


def _independent_sets(nodes: list, adjacency: dict) -> list[tuple]:
    """All non-empty independent sets of an undirected graph, deterministically.

    Enumeration is exponential in the number of mutually competing orders;
    each generated set is conflict-free by construction (candidates are
    restricted to nodes non-adjacent to every node already chosen).
    """
    results: list[tuple] = []

    def visit(current: tuple, candidates: list) -> None:
        if current:
            results.append(current)
        for idx, node in enumerate(candidates):
            blocked = adjacency.get(node, frozenset())
            remaining = [c for c in candidates[idx + 1 :] if c not in blocked]
            visit(current + (node,), remaining)

    visit((), sorted(nodes))
    return results


def adjudicate(
    events: Sequence,
    shared_authenticators: Sequence[SharedAuthenticator] = (),
    revocable_period: Any = None,
    as_of: Any = None,
) -> AdjudicationResult:
    """Adjudicate recovery orders from an unordered event log.

    Parameters
    ----------
    events:
        Log of :mod:`recovery_adjudication.events` instances, in any delivery
        order; replay sorts by ``(ts, seq)``.
    shared_authenticators:
        Static authenticator-sharing relationships used to build the
        competition graph.
    revocable_period:
        Length of the revocation window added to each order's open time. An
        order may carry its own ``revocable_period`` override.
    as_of:
        Decision horizon. Defaults to the largest event timestamp. An order
        whose earliest finalizable instant lies after it stays blocked.
    """
    events = list(events)
    if not events:
        raise ValueError("adjudicate requires at least one event")

    def _is_negative(period: Any) -> bool:
        # Duck-typed: works for numbers and datetime.timedelta alike.
        try:
            return period < type(period)(0)
        except TypeError:
            return False

    if revocable_period is not None and _is_negative(revocable_period):
        raise ValueError("revocable_period must be non-negative")

    anomalies: list[Anomaly] = []
    ordered = sorted(events, key=lambda e: (e.ts, e.seq))
    if as_of is None:
        # The horizon must reach at least the end of every recorded freeze
        # window: a receipt's event ``ts`` is its recording time, which can
        # precede the freeze interval it describes.
        horizon_candidates = [e.ts for e in ordered]
        for event in ordered:
            if isinstance(event, FreezeReceiptRecorded):
                horizon_candidates.append(event.end_ts)
        as_of = max(horizon_candidates)

    requests: dict[str, RecoveryRequested] = {}
    receipts: list[FreezeReceiptRecorded] = []
    revocations: list[RecoveryRevoked] = []
    for event in ordered:
        if isinstance(event, RecoveryRequested):
            requests.setdefault(event.order_id, event)
        elif isinstance(event, FreezeReceiptRecorded):
            receipts.append(event)
        elif isinstance(event, RecoveryRevoked):
            revocations.append(event)

    # ---- freeze scope replay from raw linkage events ----------------------
    replay = replay_freeze_scopes(ordered, anomalies=anomalies)
    scopes: dict[str, tuple] = replay.scopes

    # ---- revocations judged at event time ---------------------------------
    effective_revocations: dict[str, RecoveryRevoked] = {}
    for rev in revocations:
        req = requests.get(rev.order_id)
        if req is None:
            anomalies.append(
                Anomaly(
                    code="revocation_unknown_order",
                    message=(
                        f"revocation references unknown order {rev.order_id!r}"
                    ),
                    order_id=rev.order_id,
                    ts=rev.ts,
                )
            )
            continue
        if rev.ts < req.ts:
            # A revocation predating the order cannot revoke a later order.
            anomalies.append(
                Anomaly(
                    code="stale_revocation",
                    message=(
                        f"revocation at {rev.ts!r} predates order opened at "
                        f"{req.ts!r}; it cannot touch the later order"
                    ),
                    order_id=rev.order_id,
                    ts=rev.ts,
                )
            )
            continue
        period = req.revocable_period
        if period is None:
            period = revocable_period
        if period is None:
            anomalies.append(
                Anomaly(
                    code="revocation_without_window",
                    message=(
                        "no revocable period configured; revocation cannot be "
                        "accepted within a window"
                    ),
                    order_id=rev.order_id,
                    ts=rev.ts,
                )
            )
            continue
        window_end = req.ts + period
        if rev.ts >= window_end:
            anomalies.append(
                Anomaly(
                    code="expired_revocation",
                    message=(
                        f"revocation at {rev.ts!r} arrived after revocable "
                        f"window ending at {window_end!r}"
                    ),
                    order_id=rev.order_id,
                    ts=rev.ts,
                )
            )
            continue
        if rev.order_id in effective_revocations:
            anomalies.append(
                Anomaly(
                    code="duplicate_revocation",
                    message="order already revoked; later revocation ignored",
                    order_id=rev.order_id,
                    ts=rev.ts,
                )
            )
            continue
        effective_revocations[rev.order_id] = rev

    # ---- receipt validation against domain, time, scope -------------------
    # order_id -> identity_id -> merged coverage intervals
    coverage: dict[str, dict[str, list[tuple]]] = {}
    for rcpt in receipts:
        req = requests.get(rcpt.order_id)
        if req is None:
            anomalies.append(
                Anomaly(
                    code="receipt_unknown_order",
                    message=(
                        f"receipt references unknown order {rcpt.order_id!r}"
                    ),
                    order_id=rcpt.order_id,
                    ts=rcpt.ts,
                )
            )
            continue
        if rcpt.issuer_domain != req.request_domain:
            anomalies.append(
                Anomaly(
                    code="domain_mismatch",
                    message=(
                        f"receipt issuer {rcpt.issuer_domain!r} does not match "
                        f"request domain {req.request_domain!r}"
                    ),
                    order_id=rcpt.order_id,
                    ts=rcpt.ts,
                )
            )
            continue
        if rcpt.start_ts < req.ts or rcpt.end_ts <= req.ts:
            anomalies.append(
                Anomaly(
                    code="antedated_receipt",
                    message=(
                        "receipt freeze window predates the recovery request "
                        f"opened at {req.ts!r}"
                    ),
                    order_id=rcpt.order_id,
                    ts=rcpt.ts,
                )
            )
            continue
        interval = normalize(rcpt.start_ts, rcpt.end_ts)
        if interval is None:
            anomalies.append(
                Anomaly(
                    code="malformed_receipt_interval",
                    message=(
                        f"empty/backwards freeze interval "
                        f"[{rcpt.start_ts!r}, {rcpt.end_ts!r})"
                    ),
                    order_id=rcpt.order_id,
                    ts=rcpt.ts,
                )
            )
            continue
        scope = scopes.get(rcpt.order_id, ())
        if rcpt.identity_id not in scope:
            anomalies.append(
                Anomaly(
                    code="receipt_identity_out_of_scope",
                    message=(
                        f"identity {rcpt.identity_id!r} was never associated "
                        f"with the account while order {rcpt.order_id!r} was open"
                    ),
                    order_id=rcpt.order_id,
                    ts=rcpt.ts,
                )
            )
            continue
        per_identity = coverage.setdefault(rcpt.order_id, {})
        per_identity.setdefault(rcpt.identity_id, []).append(interval)

    for oid in coverage:
        for identity_id in list(coverage[oid]):
            coverage[oid][identity_id] = merge(coverage[oid][identity_id])

    # ---- per-order decisions ----------------------------------------------
    decisions: list[OrderDecision] = []
    finalizable_ts: dict[str, Any] = {}

    for oid, req in requests.items():
        scope = scopes.get(oid, ())
        order_anoms = tuple(a for a in anomalies if a.order_id == oid)
        period = req.revocable_period
        if period is None:
            period = revocable_period
        if period is not None and _is_negative(period):
            raise ValueError(
                f"revocable_period for order {oid!r} must be non-negative"
            )
        not_before = req.ts if period is None else req.ts + period

        if oid in effective_revocations:
            decisions.append(
                OrderDecision(
                    order_id=oid,
                    status=REVOKED,
                    not_before_ts=not_before,
                    freeze_scope=scope,
                    common_windows=(),
                    anomalies=order_anoms,
                )
            )
            continue

        if not scope:
            decisions.append(
                OrderDecision(
                    order_id=oid,
                    status=BLOCKED,
                    blocked_reason=REASON_EMPTY_SCOPE,
                    not_before_ts=not_before,
                    freeze_scope=scope,
                    common_windows=(),
                    anomalies=order_anoms,
                )
            )
            continue

        order_coverage = coverage.get(oid, {})
        missing = [i for i in scope if i not in order_coverage]
        if missing:
            decisions.append(
                OrderDecision(
                    order_id=oid,
                    status=BLOCKED,
                    blocked_reason=REASON_UNCOVERED_IDENTITY,
                    not_before_ts=not_before,
                    freeze_scope=scope,
                    common_windows=(),
                    anomalies=order_anoms + (
                        Anomaly(
                            code=REASON_UNCOVERED_IDENTITY,
                            message=(
                                f"identities {tuple(missing)} have no accepted "
                                "freeze receipt"
                            ),
                            order_id=oid,
                        ),
                    ),
                )
            )
            continue

        common = intersection([order_coverage[i] for i in scope])
        if not common:
            decisions.append(
                OrderDecision(
                    order_id=oid,
                    status=BLOCKED,
                    blocked_reason=REASON_NO_COMMON_WINDOW,
                    not_before_ts=not_before,
                    freeze_scope=scope,
                    common_windows=(),
                    anomalies=order_anoms,
                )
            )
            continue

        earliest = earliest_covered_instant(common, not_before, as_of)
        if earliest is None:
            decisions.append(
                OrderDecision(
                    order_id=oid,
                    status=BLOCKED,
                    blocked_reason=REASON_NOT_BY_AS_OF,
                    not_before_ts=not_before,
                    freeze_scope=scope,
                    common_windows=tuple(common),
                    anomalies=order_anoms,
                )
            )
            continue

        finalizable_ts[oid] = earliest
        decisions.append(
            OrderDecision(
                order_id=oid,
                status=FINALIZABLE,
                earliest_finalizable_ts=earliest,
                not_before_ts=not_before,
                freeze_scope=scope,
                common_windows=tuple(common),
                anomalies=order_anoms,
            )
        )

    # ---- competition graph over shared authenticators ---------------------
    identity_to_auths: dict[str, set[str]] = {}
    for sa in shared_authenticators:
        for identity_id in sa.identity_ids:
            identity_to_auths.setdefault(identity_id, set()).add(
                sa.authenticator_id
            )

    order_auths: dict[str, set[str]] = {}
    for oid, scope in scopes.items():
        touched: set[str] = set()
        for identity_id in scope:
            touched.update(identity_to_auths.get(identity_id, ()))
        if touched:
            order_auths[oid] = touched

    edges: set[tuple] = set()
    finals = sorted(finalizable_ts)
    adjacency: dict[str, frozenset] = {oid: frozenset() for oid in finals}
    for idx, a in enumerate(finals):
        for b in finals[idx + 1 :]:
            if order_auths.get(a, set()) & order_auths.get(b, set()):
                edges.add((a, b))
                adjacency[a] = adjacency[a] | frozenset((b,))
                adjacency[b] = adjacency[b] | frozenset((a,))

    # ---- all simultaneously-finalizable combinations ----------------------
    combos: list[CompletionCombo] = []
    for member_set in _independent_sets(finals, adjacency):
        member_frozen = frozenset(member_set)
        is_maximal = all(
            bool(member_frozen & adjacency[node])
            for node in finals
            if node not in member_frozen
        )
        combos.append(
            CompletionCombo(
                order_ids=member_set,
                finalizable_at_ts=max(finalizable_ts[o] for o in member_set),
                is_maximal=is_maximal,
            )
        )
    combos.sort(key=lambda c: (len(c.order_ids), c.order_ids))

    return AdjudicationResult(
        decisions=tuple(decisions),
        combos=tuple(combos),
        competition_edges=tuple(sorted(edges)),
        anomalies=tuple(anomalies),
        freeze_scopes=dict(scopes),
    )
