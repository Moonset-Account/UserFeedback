"""Enumerations for the federated logout coordinator.

Every token is a stable string value so that reports and synthetic receipt
events can be serialised (e.g. to JSON) without relying on enum identity.
"""

from __future__ import annotations

from enum import Enum


class ChannelKind(str, Enum):
    """Notification channels a business system accepts.

    ``DIRECT_BACKCHANNEL``
        Coordinator -> business system, server-to-server.
    ``PROXY_BACKCHANNEL``
        Coordinator -> the system's own upstream proxy -> system.  Some
        systems are only reachable through such a proxy.
    ``FRONTCHANNEL_BROWSER``
        Notification is carried through the browser (redirect / iframe /
        postMessage) and must be confirmed in the browser foreground.
    """

    DIRECT_BACKCHANNEL = "direct_backchannel"
    PROXY_BACKCHANNEL = "proxy_backchannel"
    FRONTCHANNEL_BROWSER = "frontchannel_browser"


class ConfirmationKind(str, Enum):
    """What kind of confirmation a hop still needs in order to settle."""

    COMPLETE_RECEIPT = "complete_receipt"
    """A complete, valid back-channel / proxy receipt proving the leaf
    session was actually ended."""

    FOREGROUND_CONFIRMATION = "foreground_confirmation"
    """An explicit browser-foreground confirmation event.  A background
    delivery sign-off never satisfies this requirement."""


class ReceiptKind(str, Enum):
    """Kinds of receipt events that may arrive at the coordinator."""

    DELIVERY_ACK = "delivery_ack"
    """Background sign-off: the notification was received / queued.
    Weak evidence only -- it never settles a branch."""

    COMPLETE_RECEIPT = "complete_receipt"
    """A complete and valid receipt proving the concrete leaf session is
    logged out."""

    FOREGROUND_CONFIRM = "foreground_confirm"
    """A confirmation produced by the browser foreground flow."""

    LOGOUT_FAILURE = "logout_failure"
    """The notifier explicitly reported that logout could not be completed."""


class HopState(str, Enum):
    """Lifecycle state of one notification hop (one route to one leaf)."""

    PENDING = "pending"
    """Route modelled, initial notification not issued yet."""

    IN_FLIGHT = "in_flight"
    """A notification attempt has been dispatched and is awaiting events."""

    NOTIFIED = "notified"
    """A weak delivery acknowledgement was recorded; the settlement-grade
    confirmation is still outstanding."""

    SETTLED = "settled"
    """A sufficient, complete, valid receipt settled this hop."""

    TIMED_OUT = "timed_out"
    """The current attempt's deadline elapsed without sufficient evidence;
    the hop is a retry candidate."""

    FAILED = "failed"
    """An explicit logout-failure receipt was recorded; retry candidate."""

    EXHAUSTED = "exhausted"
    """All configured attempts have been used; the hop remains unresolved."""

    SUPERSEDED = "superseded"
    """The same leaf session was settled through another route (for example
    the second of two proxies); this hop no longer needs to progress."""


class CampaignStatus(str, Enum):
    """Aggregate status of one SSO login's logout campaign."""

    IN_PROGRESS = "in_progress"
    COMPLETE = "complete"


class ReceiptOutcome(str, Enum):
    """Result of applying one receipt event."""

    ACCEPTED_SETTLED = "accepted_settled"
    ACCEPTED_NOTIFIED = "accepted_notified"
    ACCEPTED_FAILURE = "accepted_failure"
    ALREADY_SETTLED = "already_settled"
    DUPLICATE = "duplicate_receipt"
    REJECTED_UNKNOWN_CAMPAIGN = "rejected_unknown_campaign"
    REJECTED_UNKNOWN_LEAF = "rejected_unknown_leaf"
    REJECTED_USER_MISMATCH = "rejected_user_mismatch"
    REJECTED_UNKNOWN_HOP = "rejected_unknown_hop"
    REJECTED_ROUTE_MISMATCH = "rejected_route_mismatch"
    REJECTED_INVALID = "rejected_invalid_receipt"
    REJECTED_INCOMPLETE = "rejected_incomplete_receipt"
    REJECTED_CORRELATION = "rejected_correlation"

    @property
    def is_rejection(self) -> bool:
        return self.value.startswith("rejected_")
