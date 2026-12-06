"""Federated logout coordinator.

The coordinator owns one logout campaign per SSO login.  A campaign contains
leaf sessions (the concrete sessions opened in business systems) and hops
(the notification routes, possibly two proxies for one leaf, possibly a
browser-foreground branch).

Settlement rules implemented here (all derived from the task statement):

* **Per-session settlement.**  Receipts are matched on
  ``sso_session_id`` + ``leaf_session_id`` (plus an optional ``user_id``
  cross-check).  A receipt for one login / leaf can never settle another
  login of the same user or a sibling leaf.
* **Foreground vs background.**  A hop whose requirement is
  ``FOREGROUND_CONFIRMATION`` is only settled by a
  ``FOREGROUND_CONFIRM`` receipt.  A ``DELIVERY_ACK`` (background sign-off)
  moves the hop to ``NOTIFIED`` at most -- it only proves notification
  receipt.
* **Two proxies, one leaf.**  A leaf may have several proxy hops.  Any one
  sufficient complete valid receipt settles the leaf; sibling hops are
  marked ``SUPERSEDED``.  A receipt correlated to leaf X is never applied
  to leaf Y.
* **Partial timeout and retry.**  ``advance`` closes deadlines and marks
  hops ``TIMED_OUT``; ``retry_missing`` opens new attempts for hops that
  still have budget.  ``report`` / ``WaitingItem`` state exactly which hop
  is waiting for which confirmation.

The coordinator performs no I/O: dispatching returns :class:`Dispatch`
intents and receipt events are fed in by the caller (or by a test double).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional, Sequence

from .clock import Clock
from .enums import (
    CampaignStatus,
    ConfirmationKind,
    HopState,
    ReceiptKind,
    ReceiptOutcome,
)
from .errors import ConfigurationError, UnknownCampaignError
from .model import (
    CampaignReport,
    Dispatch,
    LoginParticipation,
    LogoutSpec,
    Receipt,
    ReceiptResult,
    RetryResult,
    RouteSpec,
    SystemChannelPolicy,
    TimeoutReport,
    WaitingItem,
)
from .spec import build_logout_spec, validate_spec
from .validation import default_verifier, validate_receipt


# ---------------------------------------------------------------------------
# Internal mutable aggregates
# ---------------------------------------------------------------------------


@dataclass
class _Attempt:
    attempt: int
    dispatch_id: str
    notification_ref: str
    issued_at: float
    deadline_at: float


@dataclass
class _Hop:
    spec: RouteSpec
    state: HopState = HopState.PENDING
    attempts: list[_Attempt] = field(default_factory=list)
    receipts: list[Receipt] = field(default_factory=list)
    last_receipt_kind: Optional[ReceiptKind] = None
    last_receipt_id: Optional[str] = None
    notification_delivered: bool = False
    settled_at: Optional[float] = None
    settled_receipt_id: Optional[str] = None
    failure_reason: Optional[str] = None
    timed_out_at: Optional[float] = None
    superseded_reason: Optional[str] = None

    @property
    def current_attempt(self) -> Optional[_Attempt]:
        return self.attempts[-1] if self.attempts else None

    @property
    def attempts_used(self) -> int:
        return len(self.attempts)


@dataclass
class _Leaf:
    leaf_session_id: str
    system_id: str
    user_id: str
    hops: dict[str, _Hop]
    settled_via: Optional[str] = None
    settled_at: Optional[float] = None


@dataclass
class _Campaign:
    spec: LogoutSpec
    leaves: dict[str, _Leaf]
    completed_at: Optional[float] = None


# ---------------------------------------------------------------------------
# Coordinator
# ---------------------------------------------------------------------------


class LogoutCoordinator:
    """Coordinate federated logout across systems, proxies and channels."""

    def __init__(
        self,
        clock: Optional[Clock] = None,
        verifier=None,
    ) -> None:
        self._clock: Clock = clock if clock is not None else time.monotonic
        self._verifier = verifier or default_verifier
        self._campaigns: dict[str, _Campaign] = {}
        # Coordinator-wide dedupe of receipt event ids (at-least-once delivery).
        self._seen_receipt_ids: set[str] = set()

    # -- time ----------------------------------------------------------------

    def _now(self, now: Optional[float]) -> float:
        return float(now) if now is not None else float(self._clock())

    # -- construction --------------------------------------------------------

    def start(
        self,
        participation: LoginParticipation,
        policies: Sequence[SystemChannelPolicy],
        *,
        now: Optional[float] = None,
    ) -> CampaignReport:
        """Build the spec from the three stated inputs and start a campaign.

        ``participation`` is the login-confirmed participation graph and
        ``policies`` are the per-system accepted notification channels
        (with upstream proxy topology).  Returns the initial report.
        """

        spec = build_logout_spec(participation, policies)
        return self.start_spec(spec, now=now)

    def start_spec(self, spec: LogoutSpec, *, now: Optional[float] = None) -> CampaignReport:
        """Start a campaign from an already-resolved :class:`LogoutSpec`."""

        validate_spec(spec)
        if spec.sso_session_id in self._campaigns:
            raise ConfigurationError(
                f"logout campaign {spec.sso_session_id!r} already exists; "
                "one SSO login has exactly one campaign"
            )

        leaves: dict[str, _Leaf] = {}
        for participant in spec.participants:
            hops = {
                route.hop_id: _Hop(spec=route)
                for route in participant.routes
            }
            leaves[participant.leaf_session_id] = _Leaf(
                leaf_session_id=participant.leaf_session_id,
                system_id=participant.system_id,
                user_id=spec.user_id,
                hops=hops,
            )

        self._campaigns[spec.sso_session_id] = _Campaign(spec=spec, leaves=leaves)
        return self.report(spec.sso_session_id, now=now)

    def list_campaign_ids(self) -> tuple[str, ...]:
        return tuple(self._campaigns.keys())

    def _require_campaign(self, campaign_id: str) -> _Campaign:
        try:
            return self._campaigns[campaign_id]
        except KeyError:
            raise UnknownCampaignError(
                f"no logout campaign for sso_session_id {campaign_id!r}"
            ) from None

    # -- dispatch ------------------------------------------------------------

    def dispatch_pending(
        self,
        campaign_id: str,
        *,
        now: Optional[float] = None,
    ) -> list[Dispatch]:
        """Issue the initial notification for every ``PENDING`` hop.

        Returns the outbound :class:`Dispatch` intents (the coordinator does
        not send them itself).  Each hop gets attempt 1 and a deadline.
        """

        campaign = self._require_campaign(campaign_id)
        timestamp = self._now(now)
        dispatches: list[Dispatch] = []
        for leaf in campaign.leaves.values():
            for hop in leaf.hops.values():
                if hop.state is HopState.PENDING:
                    dispatches.append(self._open_attempt(campaign, leaf, hop, timestamp))
        return dispatches

    def _open_attempt(
        self,
        campaign: _Campaign,
        leaf: _Leaf,
        hop: _Hop,
        timestamp: float,
    ) -> Dispatch:
        route = hop.spec
        attempt_no = hop.attempts_used + 1
        dispatch_id = f"{campaign.spec.sso_session_id}::{route.hop_id}::a{attempt_no}"
        notification_ref = f"logout-notification:{dispatch_id}"
        deadline_at = timestamp + float(route.timeout_seconds)
        hop.attempts.append(
            _Attempt(
                attempt=attempt_no,
                dispatch_id=dispatch_id,
                notification_ref=notification_ref,
                issued_at=timestamp,
                deadline_at=deadline_at,
            )
        )
        hop.state = HopState.IN_FLIGHT
        hop.timed_out_at = None
        return Dispatch(
            dispatch_id=dispatch_id,
            campaign_id=campaign.spec.sso_session_id,
            hop_id=route.hop_id,
            leaf_session_id=leaf.leaf_session_id,
            system_id=route.system_id,
            channel=route.channel,
            requirement=route.requirement,
            via_proxy=route.via_proxy,
            attempt=attempt_no,
            issued_at=timestamp,
            deadline_at=deadline_at,
            timeout_seconds=float(route.timeout_seconds),
            notification_ref=notification_ref,
        )

    # -- timeouts and retries ------------------------------------------------

    def advance(self, campaign_id: str, *, now: Optional[float] = None) -> TimeoutReport:
        """Advance time and close attempts whose deadline has elapsed.

        Hops in ``IN_FLIGHT`` or ``NOTIFIED`` whose current deadline is
        ``<= now`` become ``TIMED_OUT``.  Settled/superseded hops and hops
        already closed are untouched.
        """

        campaign = self._require_campaign(campaign_id)
        timestamp = self._now(now)
        newly_timed_out: list[WaitingItem] = []

        for leaf in campaign.leaves.values():
            for hop in leaf.hops.values():
                if hop.state not in (HopState.IN_FLIGHT, HopState.NOTIFIED):
                    continue
                attempt = hop.current_attempt
                if attempt is None or attempt.deadline_at > timestamp:
                    continue
                hop.state = HopState.TIMED_OUT
                hop.timed_out_at = timestamp
                newly_timed_out.append(self._waiting_item(campaign, leaf, hop))

        return TimeoutReport(
            now=timestamp,
            newly_timed_out=tuple(newly_timed_out),
            report=self.report(campaign_id, now=timestamp),
        )

    def retry_missing(
        self,
        campaign_id: str,
        *,
        now: Optional[float] = None,
    ) -> RetryResult:
        """Retry every closed, retryable missing hop.

        ``TIMED_OUT`` and ``FAILED`` hops with attempts left get a new
        attempt and a fresh :class:`Dispatch`.  Hops that have used all
        attempts are promoted to ``EXHAUSTED`` and reported in
        ``RetryResult.exhausted``.  Settled and superseded hops are never
        retried.
        """

        campaign = self._require_campaign(campaign_id)
        timestamp = self._now(now)
        dispatches: list[Dispatch] = []
        retried: list[str] = []
        exhausted: list[WaitingItem] = []

        for leaf in campaign.leaves.values():
            for hop in leaf.hops.values():
                if hop.state not in (HopState.TIMED_OUT, HopState.FAILED):
                    continue
                route = hop.spec
                if hop.attempts_used >= int(route.max_attempts):
                    hop.state = HopState.EXHAUSTED
                    exhausted.append(self._waiting_item(campaign, leaf, hop))
                    continue
                dispatch = self._open_attempt(campaign, leaf, hop, timestamp)
                dispatches.append(dispatch)
                retried.append(route.hop_id)

        return RetryResult(
            now=timestamp,
            dispatches=tuple(dispatches),
            retried_hop_ids=tuple(retried),
            exhausted=tuple(exhausted),
            report=self.report(campaign_id, now=timestamp),
        )

    # -- receipts ------------------------------------------------------------

    def apply_receipt(
        self,
        receipt: Receipt,
        *,
        now: Optional[float] = None,
    ) -> ReceiptResult:
        """Apply one receipt event to the coordinator.

        Every correlation / validity failure is returned as a
        :class:`ReceiptResult` with a ``REJECTED_*`` outcome and never
        mutates settlement state.
        """

        timestamp = self._now(now)

        if receipt.receipt_id in self._seen_receipt_ids:
            return self._duplicate_result(receipt)

        rejection = validate_receipt(receipt)
        if rejection is not None:
            return self._rejection(receipt, rejection, str(rejection))

        try:
            if not self._verifier(receipt):
                return self._rejection(
                    receipt,
                    ReceiptOutcome.REJECTED_INVALID,
                    "transport verifier rejected the receipt (e.g. bad signature)",
                )
        except Exception as exc:  # defensive: a broken verifier must not settle
            return self._rejection(
                receipt,
                ReceiptOutcome.REJECTED_INVALID,
                f"receipt verifier error: {exc}",
            )

        self._seen_receipt_ids.add(receipt.receipt_id)

        campaign = self._campaigns.get(receipt.sso_session_id)
        if campaign is None:
            return self._rejection(
                receipt,
                ReceiptOutcome.REJECTED_UNKNOWN_CAMPAIGN,
                f"no campaign for sso_session_id={receipt.sso_session_id!r}; "
                "a receipt cannot end a login that was never coordinated",
            )

        if receipt.user_id is not None and receipt.user_id != campaign.spec.user_id:
            return self._rejection(
                receipt,
                ReceiptOutcome.REJECTED_USER_MISMATCH,
                f"receipt user_id={receipt.user_id!r} does not match campaign "
                f"user_id={campaign.spec.user_id!r}",
            )

        leaf = campaign.leaves.get(receipt.leaf_session_id)
        if leaf is None:
            return self._rejection(
                receipt,
                ReceiptOutcome.REJECTED_UNKNOWN_LEAF,
                f"leaf_session_id={receipt.leaf_session_id!r} is not part of "
                f"SSO login {receipt.sso_session_id!r}; receipts from another "
                "login of the same user cannot settle this session",
            )

        hop, mismatch = self._resolve_hop(campaign, leaf, receipt)
        if hop is None:
            return self._rejection(receipt, mismatch, self._mismatch_message(receipt))

        return self._process_receipt(campaign, leaf, hop, receipt, timestamp)

    def _duplicate_result(self, receipt: Receipt) -> ReceiptResult:
        campaign = self._campaigns.get(receipt.sso_session_id)
        leaf = campaign.leaves.get(receipt.leaf_session_id) if campaign else None
        hop = None
        if leaf is not None:
            if receipt.hop_id:
                hop = leaf.hops.get(receipt.hop_id)
            elif receipt.via_proxy:
                matches = [h for h in leaf.hops.values() if h.spec.via_proxy == receipt.via_proxy]
                hop = matches[0] if len(matches) == 1 else None
            elif leaf.settled_via:
                hop = leaf.hops.get(leaf.settled_via)
        return ReceiptResult(
            outcome=ReceiptOutcome.DUPLICATE,
            receipt_id=receipt.receipt_id,
            campaign_id=receipt.sso_session_id,
            leaf_session_id=receipt.leaf_session_id,
            hop_id=hop.spec.hop_id if hop is not None else receipt.hop_id,
            leaf_settled=leaf.settled_via is not None if leaf else False,
            campaign_complete=self._campaign_complete(campaign) if campaign else False,
            awaiting=hop.spec.requirement if hop is not None else None,
            message=f"receipt_id={receipt.receipt_id!r} already applied; ignored",
        )

    @staticmethod
    def _rejection(receipt: Receipt, outcome: ReceiptOutcome, message: str) -> ReceiptResult:
        return ReceiptResult(
            outcome=outcome,
            receipt_id=receipt.receipt_id,
            campaign_id=receipt.sso_session_id,
            leaf_session_id=receipt.leaf_session_id,
            hop_id=receipt.hop_id,
            leaf_settled=False,
            campaign_complete=False,
            awaiting=None,
            message=message,
        )

    @staticmethod
    def _mismatch_message(receipt: Receipt) -> str:
        if receipt.hop_id:
            return (
                f"hop_id={receipt.hop_id!r} is not registered for leaf "
                f"{receipt.leaf_session_id!r}"
            )
        return (
            f"via_proxy={receipt.via_proxy!r} has no route to leaf "
            f"{receipt.leaf_session_id!r}; a receipt from another proxy or "
            "leaf cannot be used as evidence here"
        )

    def _resolve_hop(self, campaign: _Campaign, leaf: _Leaf, receipt: Receipt):
        """Resolve the exact hop a receipt is evidence for.

        Returns ``(hop, None)`` or ``(None, rejection_outcome)``.
        """

        if receipt.hop_id is not None:
            hop = leaf.hops.get(receipt.hop_id)
            if hop is None:
                return None, ReceiptOutcome.REJECTED_UNKNOWN_HOP
            return hop, None

        if receipt.via_proxy is not None:
            matches = [h for h in leaf.hops.values() if h.spec.via_proxy == receipt.via_proxy]
            if not matches:
                return None, ReceiptOutcome.REJECTED_ROUTE_MISMATCH
            if len(matches) == 1:
                return matches[0], None
            # Defensive: duplicate proxy bindings are rejected at spec build,
            # but pick deterministically if a hand-built spec slipped through.
            return sorted(matches, key=lambda h: h.spec.hop_id)[0], None

        return self._pick_leaf_hop(leaf, receipt), None

    @staticmethod
    def _pick_leaf_hop(leaf: _Leaf, receipt: Receipt) -> _Hop:
        hops = list(leaf.hops.values())
        kind = ReceiptKind(receipt.kind)

        if leaf.settled_via is not None:
            settled = leaf.hops.get(leaf.settled_via)
            if settled is not None:
                return settled

        # Prefer a route whose required evidence matches the receipt kind and
        # which is still unresolved; fall back to the first unresolved hop.
        def rank(hop: _Hop) -> tuple[int, int]:
            route = hop.spec
            kind_match = 0 if LogoutCoordinator._is_sufficient(kind, route.requirement) else 1
            unresolved = 0 if hop.state not in (HopState.SETTLED, HopState.SUPERSEDED) else 1
            return (kind_match, unresolved)

        return sorted(hops, key=lambda h: (rank(h), h.spec.hop_id))[0]

    def _process_receipt(
        self,
        campaign: _Campaign,
        leaf: _Leaf,
        hop: _Hop,
        receipt: Receipt,
        timestamp: float,
    ) -> ReceiptResult:
        route = hop.spec
        kind = ReceiptKind(receipt.kind)

        hop.receipts.append(receipt)
        hop.last_receipt_id = receipt.receipt_id
        hop.last_receipt_kind = kind

        # Explicit failure: record and let retry_missing pick it up.
        if kind is ReceiptKind.LOGOUT_FAILURE:
            hop.state = HopState.FAILED
            hop.failure_reason = receipt.detail or "upstream reported logout failure"
            return self._result(
                campaign, leaf, hop, ReceiptOutcome.ACCEPTED_FAILURE,
                message=(
                    f"failure receipt on hop {route.hop_id!r}: {hop.failure_reason}"
                ),
            )

        # Weak background sign-off: delivery evidence only.
        if kind is ReceiptKind.DELIVERY_ACK:
            hop.notification_delivered = True
            if hop.state in (HopState.PENDING, HopState.IN_FLIGHT):
                hop.state = HopState.NOTIFIED
            return self._result(
                campaign, leaf, hop, ReceiptOutcome.ACCEPTED_NOTIFIED,
                message=(
                    f"background delivery acknowledgement on hop {route.hop_id!r} "
                    f"recorded; {route.requirement.value} still required"
                ),
            )

        # Settlement-grade event: check evidence strength against the hop's
        # required confirmation class.
        if not self._is_sufficient(kind, route.requirement):
            hop.notification_delivered = True
            if hop.state in (HopState.PENDING, HopState.IN_FLIGHT):
                hop.state = HopState.NOTIFIED
            return self._result(
                campaign, leaf, hop, ReceiptOutcome.ACCEPTED_NOTIFIED,
                message=(
                    f"receipt kind {kind.value} is not sufficient for hop "
                    f"{route.hop_id!r} requiring {route.requirement.value}; "
                    "the branch remains unresolved"
                ),
            )

        # Sufficient evidence -> settle the hop and, if first, the leaf.
        was_leaf_settled = leaf.settled_via is not None
        if hop.state is not HopState.SETTLED:
            hop.state = HopState.SETTLED
            hop.settled_at = receipt.received_at or timestamp
            hop.settled_receipt_id = receipt.receipt_id

        if leaf.settled_via is None:
            leaf.settled_via = route.hop_id
            leaf.settled_at = receipt.received_at or timestamp
            for other in leaf.hops.values():
                if other is hop or other.state is HopState.SETTLED:
                    continue
                other.state = HopState.SUPERSEDED
                other.superseded_reason = (
                    f"leaf {leaf.leaf_session_id!r} settled via hop {route.hop_id!r}"
                )

        campaign_complete = self._campaign_complete(campaign)
        if campaign_complete and campaign.completed_at is None:
            campaign.completed_at = timestamp

        outcome = (
            ReceiptOutcome.ALREADY_SETTLED
            if was_leaf_settled
            else ReceiptOutcome.ACCEPTED_SETTLED
        )
        return self._result(
            campaign, leaf, hop, outcome,
            message=(
                f"leaf {leaf.leaf_session_id!r} settled via hop {route.hop_id!r} "
                f"with receipt {receipt.receipt_id!r}"
            ),
        )

    @staticmethod
    def _is_sufficient(kind: ReceiptKind, requirement: ConfirmationKind) -> bool:
        if requirement is ConfirmationKind.FOREGROUND_CONFIRMATION:
            # A foreground-required branch is only closed by the browser
            # foreground confirmation.  Background sign-offs and even
            # back-channel grade receipts cannot testify for this branch.
            return kind is ReceiptKind.FOREGROUND_CONFIRM
        # Back-channel / proxy branch: any complete valid receipt settles; a
        # foreground confirmation is stronger evidence and also accepted.
        return kind in (
            ReceiptKind.COMPLETE_RECEIPT,
            ReceiptKind.FOREGROUND_CONFIRM,
        )

    # -- reporting -----------------------------------------------------------

    def report(self, campaign_id: str, *, now: Optional[float] = None) -> CampaignReport:
        campaign = self._require_campaign(campaign_id)
        timestamp = self._now(now)
        waiting: list[WaitingItem] = []
        settled_hop_ids: list[str] = []
        settled_leaf_ids: list[str] = []

        for leaf in campaign.leaves.values():
            if leaf.settled_via is not None:
                settled_leaf_ids.append(leaf.leaf_session_id)
            for hop in leaf.hops.values():
                if hop.state is HopState.SETTLED:
                    settled_hop_ids.append(hop.spec.hop_id)
                if hop.state in (HopState.SETTLED, HopState.SUPERSEDED):
                    continue
                waiting.append(self._waiting_item(campaign, leaf, hop))

        complete = len(settled_leaf_ids) == len(campaign.leaves)
        return CampaignReport(
            campaign_id=campaign.spec.sso_session_id,
            user_id=campaign.spec.user_id,
            status=CampaignStatus.COMPLETE if complete else CampaignStatus.IN_PROGRESS,
            generated_at=timestamp,
            total_leaves=len(campaign.leaves),
            settled_leaf_ids=tuple(settled_leaf_ids),
            total_hops=len(campaign.spec.routes()),
            settled_hop_ids=tuple(settled_hop_ids),
            waiting=tuple(waiting),
        )

    def waiting(self, campaign_id: str, *, now: Optional[float] = None) -> tuple[WaitingItem, ...]:
        return self.report(campaign_id, now=now).waiting

    def _waiting_item(self, campaign: _Campaign, leaf: _Leaf, hop: _Hop) -> WaitingItem:
        route = hop.spec
        current = hop.current_attempt
        attempts_used = hop.attempts_used
        max_attempts = int(route.max_attempts)
        closed_retryable = hop.state in (HopState.TIMED_OUT, HopState.FAILED)
        retryable = closed_retryable and attempts_used < max_attempts
        exhausted = hop.state is HopState.EXHAUSTED or (
            closed_retryable and attempts_used >= max_attempts
        )
        detail = hop.failure_reason or hop.superseded_reason
        return WaitingItem(
            hop_id=route.hop_id,
            leaf_session_id=leaf.leaf_session_id,
            system_id=route.system_id,
            channel=route.channel,
            awaiting=route.requirement,
            via_proxy=route.via_proxy,
            state=hop.state,
            attempt=attempts_used,
            max_attempts=max_attempts,
            retryable=retryable,
            retries_exhausted=exhausted,
            deadline_at=current.deadline_at if current is not None else None,
            notification_delivered=hop.notification_delivered,
            last_receipt_kind=hop.last_receipt_kind,
            last_receipt_id=hop.last_receipt_id,
            detail=detail,
        )

    def _result(
        self,
        campaign: _Campaign,
        leaf: _Leaf,
        hop: _Hop,
        outcome: ReceiptOutcome,
        *,
        message: str,
    ) -> ReceiptResult:
        report = self.report(campaign.spec.sso_session_id)
        return ReceiptResult(
            outcome=outcome,
            receipt_id=(hop.receipts[-1].receipt_id if hop.receipts else ""),
            campaign_id=campaign.spec.sso_session_id,
            leaf_session_id=leaf.leaf_session_id,
            hop_id=hop.spec.hop_id,
            leaf_settled=leaf.settled_via is not None,
            campaign_complete=report.is_complete,
            awaiting=hop.spec.requirement
            if hop.state is not HopState.SETTLED
            else None,
            message=message,
        )

    @staticmethod
    def _campaign_complete(campaign: _Campaign) -> bool:
        return all(leaf.settled_via is not None for leaf in campaign.leaves.values())
