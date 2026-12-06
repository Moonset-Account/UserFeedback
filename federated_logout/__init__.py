"""Federated logout coordinator (联合登出协调器).

A offline, stdlib-only implementation of per-session federated logout with
proxy-mediated routes, browser-foreground confirmation, dual-proxy
redundancy, timeout/retry and precise waiting reports.

Quick start::

    from federated_logout import (
        LogoutCoordinator, ManualClock, LoginParticipation, LeafParticipation,
        SystemChannelPolicy, ChannelKind, Receipt, ReceiptKind,
    )

    clock = ManualClock(0.0)
    coord = LogoutCoordinator(clock=clock)
    participation = LoginParticipation(
        sso_session_id="sso-1", user_id="u-1", opened_at=0.0,
        leaves=[LeafParticipation("leaf-crm-1", "crm")],
    )
    policies = [SystemChannelPolicy(
        system_id="crm", accepted_channels=[ChannelKind.DIRECT_BACKCHANNEL],
    )]
    report = coord.start(participation, policies)
    dispatches = coord.dispatch_pending("sso-1")
    coord.apply_receipt(Receipt(
        receipt_id="r-1", sso_session_id="sso-1",
        leaf_session_id="leaf-crm-1", kind=ReceiptKind.COMPLETE_RECEIPT,
        received_at=1.0,
    ))
    print(coord.report("sso-1").is_complete)  # True

See README.md for the full API, semantics and verification scope.
"""

from __future__ import annotations

from .clock import ManualClock
from .coordinator import LogoutCoordinator
from .enums import (
    CampaignStatus,
    ChannelKind,
    ConfirmationKind,
    HopState,
    ReceiptKind,
    ReceiptOutcome,
)
from .errors import ConfigurationError, FederatedLogoutError, UnknownCampaignError
from .model import (
    CampaignReport,
    Dispatch,
    LeafParticipation,
    LoginParticipation,
    LogoutSpec,
    ParticipantSpec,
    Receipt,
    ReceiptResult,
    RetryResult,
    RouteSpec,
    SystemChannelPolicy,
    TimeoutReport,
    WaitingItem,
    default_requirement,
)
from .spec import build_logout_spec, validate_spec
from .validation import default_verifier, validate_receipt

# Descriptive alias for callers that prefer the problem-domain name.
FederatedLogoutCoordinator = LogoutCoordinator

__all__ = [
    # Main entry point
    "LogoutCoordinator",
    "FederatedLogoutCoordinator",
    "ManualClock",
    # Enums
    "ChannelKind",
    "ConfirmationKind",
    "ReceiptKind",
    "HopState",
    "CampaignStatus",
    "ReceiptOutcome",
    # Inputs / spec
    "LoginParticipation",
    "LeafParticipation",
    "SystemChannelPolicy",
    "LogoutSpec",
    "ParticipantSpec",
    "RouteSpec",
    "build_logout_spec",
    "validate_spec",
    "default_requirement",
    # Runtime events / reports
    "Receipt",
    "Dispatch",
    "ReceiptResult",
    "CampaignReport",
    "WaitingItem",
    "TimeoutReport",
    "RetryResult",
    # Validation / errors
    "validate_receipt",
    "default_verifier",
    "FederatedLogoutError",
    "ConfigurationError",
    "UnknownCampaignError",
]

__version__ = "1.0.0"
