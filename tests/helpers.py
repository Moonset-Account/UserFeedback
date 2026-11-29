"""Shared builders for the compliance-checker tests.

All timestamps are expressed in whole seconds via :data:`S`, but the model
works in integer nanoseconds throughout.
"""

from __future__ import annotations

from throttle_compliance import (
    ComplianceConfig,
    Event,
    EventKind,
    Party,
    ThrottleRule,
)

S = 1_000_000_000


def req(event_id: str, party: Party, ts_s: float, corr: str, seq: int) -> Event:
    return Event(event_id, EventKind.REQUEST, party, int(ts_s * S), corr, seq)


def ack(event_id: str, party: Party, ts_s: float, corr: str, seq: int) -> Event:
    return Event(event_id, EventKind.ACK, party, int(ts_s * S), corr, seq)


def rule(rule_id, window_s, max_acks, start_s, end_s=None) -> ThrottleRule:
    return ThrottleRule(
        rule_id,
        int(window_s * S),
        max_acks,
        int(start_s * S),
        None if end_s is None else int(end_s * S),
    )


def config(rules_by_party=None, late_cap_s=10.0) -> ComplianceConfig:
    return ComplianceConfig(
        rules_by_party=rules_by_party or {},
        late_cap_ns=int(late_cap_s * S),
    )
