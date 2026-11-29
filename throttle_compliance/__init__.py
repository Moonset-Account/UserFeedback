"""Offline compliance checker for device voice-maintenance confirmation pacing.

The checker consumes a synthetic two-sided event stream extracted from a call
and reports, per endpoint, which confirmations were released or held, which
rolling quota window each one was charged to (and which earlier events filled
it), and which requests were left unconfirmed.

See ``README.md`` for the public API, the event model and the verification
scope.
"""

from .checker import ComplianceChecker, check_compliance
from .model import (
    ACK_EVENT_STATES,
    FAILURE_MODE_CONFIRM_RELEASE_BLOCKED,
    FAILURE_MODE_QUOTA_EXCEEDED,
    MINUTE_NS,
    REQUEST_EVENT_STATES,
    SECONDS_NS,
    SEVERITY_INFO,
    SEVERITY_VIOLATION,
    ComplianceConfig,
    ComplianceReport,
    Event,
    EventKind,
    EventState,
    Finding,
    Party,
    QuotaWindow,
    StepResult,
    ThrottleRule,
    WindowExhaustion,
    other_party,
)
from .stream import config_from_dict, events_from_records

__all__ = [
    "ACK_EVENT_STATES",
    "ComplianceChecker",
    "ComplianceConfig",
    "ComplianceReport",
    "Event",
    "EventKind",
    "EventState",
    "FAILURE_MODE_CONFIRM_RELEASE_BLOCKED",
    "FAILURE_MODE_QUOTA_EXCEEDED",
    "Finding",
    "MINUTE_NS",
    "Party",
    "QuotaWindow",
    "REQUEST_EVENT_STATES",
    "SECONDS_NS",
    "SEVERITY_INFO",
    "SEVERITY_VIOLATION",
    "StepResult",
    "ThrottleRule",
    "WindowExhaustion",
    "check_compliance",
    "config_from_dict",
    "events_from_records",
    "other_party",
]
