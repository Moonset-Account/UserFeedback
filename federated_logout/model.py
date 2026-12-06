"""Public data structures (inputs and reports) of the coordinator.

The domain is built around three inputs named by the task statement:

1. :class:`LoginParticipation` -- the participation relationships confirmed
   at login: which concrete leaf sessions (actual business-system sessions)
   this single SSO login opened.
2. :class:`SystemChannelPolicy` -- the notification channels each system
   accepts, including its upstream proxy/proxies.
3. :class:`Receipt` -- the receipt events arriving while logout runs.

Everything here is a frozen dataclass so that event objects can be shared
between the coordinator and tests without accidental mutation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional

from .enums import (
    ChannelKind,
    ConfirmationKind,
    HopState,
    ReceiptKind,
    ReceiptOutcome,
    CampaignStatus,
)


# ---------------------------------------------------------------------------
# Inputs: participation relationships and channel policies
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LeafParticipation:
    """One actual session opened in one business system during a login."""

    leaf_session_id: str
    """Stable id of the concrete session inside the business system.

    This is the settlement key: two logins of the same user produce
    different leaf session ids and must never settle each other.
    """

    system_id: str
    """Identifier of the business system (must match a channel policy)."""


@dataclass(frozen=True)
class LoginParticipation:
    """Participation graph confirmed at one SSO login."""

    sso_session_id: str
    """The single SSO login instance (campaign correlation key)."""

    user_id: str
    """The authenticated user.  Used only as a defensive cross-check;
    session ids -- not the user id -- are the settlement keys."""

    leaves: Sequence[LeafParticipation]
    """All concrete sessions opened by this login, in opening order."""

    opened_at: float = 0.0
    """Login timestamp in the coordinator's time coordinate."""


@dataclass(frozen=True)
class SystemChannelPolicy:
    """Notification channels accepted by one business system."""

    system_id: str
    accepted_channels: Sequence[ChannelKind]
    """Channels the system accepts.  A ``FRONTCHANNEL_BROWSER`` entry makes
    the derived hop require browser-foreground confirmation."""

    upstream_proxies: Sequence[str] = field(default_factory=tuple)
    """Upstream proxy ids that can notify this system.

    A proxy-backchannel channel is expanded into one hop per proxy, which
    models a leaf reachable through two independent proxies.  A system that
    is only reachable through its own upstream proxy lists exactly one proxy
    and only ``PROXY_BACKCHANNEL``.
    """

    timeout_seconds: float = 30.0
    """Per-attempt deadline for routes derived from this policy."""

    max_retries: int = 2
    """Additional attempts after the initial one (so max attempts = 1 +
    ``max_retries``)."""

    @property
    def upstream_proxy(self) -> Optional[str]:
        return self.upstream_proxies[0] if self.upstream_proxies else None


# ---------------------------------------------------------------------------
# Resolved logout specification (routes / hops)
# ---------------------------------------------------------------------------


def default_requirement(channel: ChannelKind) -> ConfirmationKind:
    """The confirmation evidence a channel's terminal receipt must provide."""

    if ChannelKind(channel) is ChannelKind.FRONTCHANNEL_BROWSER:
        return ConfirmationKind.FOREGROUND_CONFIRMATION
    return ConfirmationKind.COMPLETE_RECEIPT


@dataclass(frozen=True)
class RouteSpec:
    """One notification hop: one route from the coordinator to one leaf."""

    hop_id: str
    """Stable unique id of the hop inside the campaign."""

    leaf_session_id: str
    system_id: str
    channel: ChannelKind
    requirement: ConfirmationKind
    """The kind of confirmation this hop needs to be considered settled."""

    via_proxy: Optional[str] = None
    timeout_seconds: float = 30.0
    max_retries: int = 2

    @property
    def max_attempts(self) -> int:
        return self.max_retries + 1

    @classmethod
    def create(
        cls,
        *,
        leaf_session_id: str,
        system_id: str,
        channel: ChannelKind,
        via_proxy: Optional[str] = None,
        hop_id: Optional[str] = None,
        requirement: Optional[ConfirmationKind] = None,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
    ) -> "RouteSpec":
        channel = ChannelKind(channel)
        if channel is ChannelKind.PROXY_BACKCHANNEL and not via_proxy:
            raise ValueError(
                "PROXY_BACKCHANNEL route requires via_proxy: "
                f"leaf={leaf_session_id} system={system_id}"
            )
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if hop_id is None:
            # leaf:<channel> for direct/front routes; leaf:<channel>:<proxy>
            # for proxy routes so two proxies yield distinct stable hop ids.
            hop_id = f"{leaf_session_id}:{channel.value}"
            if via_proxy:
                hop_id = f"{hop_id}:{via_proxy}"
        req = (
            ConfirmationKind(requirement)
            if requirement is not None
            else default_requirement(channel)
        )
        return cls(
            hop_id=hop_id,
            leaf_session_id=leaf_session_id,
            system_id=system_id,
            channel=channel,
            requirement=req,
            via_proxy=via_proxy,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )


@dataclass(frozen=True)
class ParticipantSpec:
    """A leaf session together with all of its notification routes."""

    leaf_session_id: str
    system_id: str
    routes: Sequence[RouteSpec]


@dataclass(frozen=True)
class LogoutSpec:
    """Fully resolved logout campaign specification."""

    sso_session_id: str
    user_id: str
    opened_at: float
    participants: Sequence[ParticipantSpec]

    def routes(self) -> list[RouteSpec]:
        return [route for participant in self.participants for route in participant.routes]

    def participant(self, leaf_session_id: str) -> Optional[ParticipantSpec]:
        for participant in self.participants:
            if participant.leaf_session_id == leaf_session_id:
                return participant
        return None


# ---------------------------------------------------------------------------
# Runtime events and outbound intents
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Receipt:
    """A receipt event observed from a channel, proxy or browser flow.

    Correlation is always performed on ``sso_session_id`` +
    ``leaf_session_id``; ``user_id`` is an optional defensive cross-check.
    """

    receipt_id: str
    """Unique event id.  Repeated delivery of the same id is idempotent."""

    sso_session_id: str
    leaf_session_id: str
    kind: ReceiptKind
    received_at: float = 0.0
    user_id: Optional[str] = None
    hop_id: Optional[str] = None
    """Explicit hop this receipt arrived on."""

    via_proxy: Optional[str] = None
    """Proxy that delivered the receipt (alternative route correlation)."""

    valid: bool = True
    """Transport/security verdict (e.g. signature verified).  A custom
    verifier may additionally inspect the event."""

    complete: bool = True
    """Whether the receipt payload is complete for its kind."""

    detail: Optional[str] = None
    proof: Mapping[str, Any] = field(default_factory=dict)
    """Synthetic proof payload (session-terminated flags, token references,
    foreground confirmation metadata, ...).  The coordinator never contacts
    the network; this is local evidence data only."""


@dataclass(frozen=True)
class Dispatch:
    """An outbound notification intent produced by the coordinator.

    The coordinator is a pure orchestrator: it never performs I/O.  A
    transport layer (outside this package, or a test double) would deliver
    the notification described here and feed :class:`Receipt` events back.
    """

    dispatch_id: str
    campaign_id: str
    hop_id: str
    leaf_session_id: str
    system_id: str
    channel: ChannelKind
    requirement: ConfirmationKind
    via_proxy: Optional[str]
    attempt: int
    issued_at: float
    deadline_at: float
    timeout_seconds: float
    notification_ref: str


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WaitingItem:
    """One hop that is still unresolved, answering *which hop awaits which
    kind of confirmation*."""

    hop_id: str
    leaf_session_id: str
    system_id: str
    channel: ChannelKind
    awaiting: ConfirmationKind
    """The confirmation still required (route requirement)."""

    via_proxy: Optional[str]
    state: HopState
    attempt: int
    max_attempts: int
    retryable: bool
    retries_exhausted: bool
    deadline_at: Optional[float]
    notification_delivered: bool
    last_receipt_kind: Optional[ReceiptKind]
    last_receipt_id: Optional[str]
    detail: Optional[str] = None


@dataclass(frozen=True)
class CampaignReport:
    """Settlement view of one SSO logout campaign."""

    campaign_id: str
    user_id: str
    status: CampaignStatus
    generated_at: float
    total_leaves: int
    settled_leaf_ids: tuple[str, ...]
    total_hops: int
    settled_hop_ids: tuple[str, ...]
    waiting: tuple[WaitingItem, ...]

    @property
    def is_complete(self) -> bool:
        return self.status is CampaignStatus.COMPLETE


@dataclass(frozen=True)
class ReceiptResult:
    """What the coordinator decided about one applied receipt."""

    outcome: ReceiptOutcome
    receipt_id: str
    campaign_id: str
    leaf_session_id: str
    hop_id: Optional[str]
    leaf_settled: bool
    campaign_complete: bool
    awaiting: Optional[ConfirmationKind]
    message: str


@dataclass(frozen=True)
class TimeoutReport:
    """Result of advancing the clock / sweeping deadlines."""

    now: float
    newly_timed_out: tuple[WaitingItem, ...]
    report: CampaignReport


@dataclass(frozen=True)
class RetryResult:
    """Result of retrying missing (timed-out / failed) hops."""

    now: float
    dispatches: tuple[Dispatch, ...]
    retried_hop_ids: tuple[str, ...]
    exhausted: tuple[WaitingItem, ...]
    report: CampaignReport
