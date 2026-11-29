"""Runs the public-API snippet printed in README §4 verbatim."""

from throttle_compliance import (
    ComplianceConfig,
    Event,
    EventKind,
    EventState,
    Party,
    ThrottleRule,
    check_compliance,
)

events = [
    Event("r0", EventKind.REQUEST, Party.CALLEE, 1_000_000_000, "c0", seq=1),
    Event("a0", EventKind.ACK, Party.CALLER, 2_000_000_000, "c0", seq=2),
]
cfg = ComplianceConfig(
    rules_by_party={
        Party.CALLER: [
            ThrottleRule("r1", window_ns=10_000_000_000, max_acks=1, effective_from_ns=0)
        ],
    },
    late_cap_ns=5_000_000_000,
)
report = check_compliance(events, cfg)
assert report.find("a0").state is EventState.RELEASED
print("README example OK")
