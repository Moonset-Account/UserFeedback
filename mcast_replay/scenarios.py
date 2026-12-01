"""Local synthetic scenarios for the replay bench.

These builders are the canonical verification data: they exercise the normal
tree replay and every required boundary/interleaving case.  The same dicts
are dumped to ``examples/*.json`` for the CLI and for file-based tests.

Time is expressed in arbitrary simulation ticks; the race scenarios use
``override_interval=8`` so a Prune at ``t=2`` arms an override timer due at
``t=10`` -- exactly the timestamp of the two explicitly ordered events.
"""

from __future__ import annotations

from typing import Any

from .model import MsgKind, override_timer_id

S1 = "10.0.0.1"
S2 = "10.0.0.2"
GROUP = "239.1.1.1"
RACE_GROUP = "239.2.2.2"
GRAFT_GROUP = "239.3.3.3"
SHARED_GROUP = "239.4.4.4"

# Race-scenario coordinates (imported by the interleaving tests).
RACE_SOURCE = S1
RACE_GROUP_ID = RACE_GROUP
RACE_SEGMENT = "lanA"
RACE_TIMER_ID = override_timer_id(RACE_SOURCE, RACE_GROUP_ID, RACE_SEGMENT)
RACE_EXPIRY_T = 10.0


def demo_topology() -> dict[str, Any]:
    """One bench router with two upstream paths and two shared LAN segments."""
    return {
        "ports": [
            {"id": "u0", "segment": "uplink0"},
            {"id": "u1", "segment": "uplink1"},
            {"id": "d0", "segment": "lanA"},
            {"id": "d1", "segment": "lanB"},
        ],
        "segments": [
            {"id": "uplink0", "port": "u0", "shared": False,
             "peers": ["U1"], "role": "upstream"},
            {"id": "uplink1", "port": "u1", "shared": False,
             "peers": ["U2"], "role": "upstream"},
            {"id": "lanA", "port": "d0", "shared": True, "peers": ["RA", "RB"]},
            {"id": "lanB", "port": "d1", "shared": True, "peers": ["RC"]},
        ],
    }


def _msg(t: float, kind: str, source: str, group: str, **kw: Any) -> dict[str, Any]:
    msg: dict[str, Any] = {"kind": kind, "source": source, "group": group}
    msg.update(kw)
    return {"t": t, "type": "message", "msg": msg}


def _data(t: float, pid: str, source: str, group: str, arrival: str) -> dict[str, Any]:
    return {
        "t": t, "type": "data", "packet_id": pid,
        "source": source, "group": group, "arrival_port": arrival,
    }


def _listener(t: float, listener: str, source: str, group: str, segment: str) -> dict[str, Any]:
    return {
        "t": t, "type": "add_listener", "listener": listener,
        "source": source, "group": group, "segment": segment,
    }


def _leave(t: float, listener: str, source: str, group: str, segment: str) -> dict[str, Any]:
    return {
        "t": t, "type": "remove_listener", "listener": listener,
        "source": source, "group": group, "segment": segment,
    }


# ---------------------------------------------------------------------------
# Normal scenario: join -> forward -> per-segment leave -> upstream prune
# -> rejoin graft + ack -> forward again.
# ---------------------------------------------------------------------------

def basic_scenario() -> dict[str, Any]:
    return {
        "name": "basic_join_forward_leave_graft",
        "description": "Normal source-tree replay with two downstream segments.",
        "topology": demo_topology(),
        "override_interval": 2.5,
        "initial_upstreams": [
            {"source": S1, "group": GROUP, "port": "u0", "neighbor": "U1"},
        ],
        "events": [
            _listener(0, "h1", S1, GROUP, "lanA"),
            _data(1, "p1", S1, GROUP, "u0"),
            _listener(2, "h2", S1, GROUP, "lanB"),
            _data(3, "p2", S1, GROUP, "u0"),
            _leave(4, "h1", S1, GROUP, "lanA"),
            _data(5, "p3", S1, GROUP, "u0"),
            _leave(6, "h2", S1, GROUP, "lanB"),
            _data(7, "p4", S1, GROUP, "u0"),
            _listener(8, "h3", S1, GROUP, "lanA"),
            _msg(9, MsgKind.GRAFT_ACK, S1, GROUP, **{"from": "U1", "seq": 1}),
            _data(10, "p5", S1, GROUP, "u0"),
        ],
    }


# ---------------------------------------------------------------------------
# Prune override revoked by another router that still has listeners.
# ---------------------------------------------------------------------------

def override_revoke_scenario() -> dict[str, Any]:
    timer_id = override_timer_id(S1, GROUP, "lanA")
    return {
        "name": "shared_segment_override_revokes_prune",
        "description": (
            "RA prunes on shared lanA; RB sends PruneOverride inside the "
            "override window, canceling the pending prune."
        ),
        "topology": demo_topology(),
        "override_interval": 8,
        "initial_upstreams": [
            {"source": S1, "group": GROUP, "port": "u0", "neighbor": "U1"},
        ],
        "events": [
            _msg(0, MsgKind.JOIN, S1, GROUP, segment="lanA", **{"from": "RA"}),
            _data(1, "ov-p1", S1, GROUP, "u0"),
            _msg(2, MsgKind.PRUNE, S1, GROUP, segment="lanA", **{"from": "RA"}),
            _data(5, "ov-p2", S1, GROUP, "u0"),
            _msg(6, MsgKind.PRUNE_OVERRIDE, S1, GROUP,
                 segment="lanA", **{"from": "RB"}),
            {"t": 10, "type": "fire_timer", "timer_id": timer_id},
            _data(11, "ov-p3", S1, GROUP, "u0"),
        ],
    }


# ---------------------------------------------------------------------------
# The two explicit same-instant orderings: override expiry vs new member.
# ---------------------------------------------------------------------------

def race_prefix_events() -> list[dict[str, Any]]:
    """Events before the t=10 race pair (shared by both orderings/tests)."""
    from .model import MsgKind

    return [
        _msg(0, MsgKind.JOIN, RACE_SOURCE, RACE_GROUP_ID,
             segment=RACE_SEGMENT, **{"from": "RA"}),
        _data(1, "race-p0", RACE_SOURCE, RACE_GROUP_ID, "u0"),
        _msg(2, MsgKind.PRUNE, RACE_SOURCE, RACE_GROUP_ID,
             segment=RACE_SEGMENT, **{"from": "RA"}),
        _data(5, "race-p-window", RACE_SOURCE, RACE_GROUP_ID, "u0"),
        _data(9, "race-p-before", RACE_SOURCE, RACE_GROUP_ID, "u0"),
    ]


def race_expiry_event() -> dict[str, Any]:
    return {"t": RACE_EXPIRY_T, "type": "fire_timer", "timer_id": RACE_TIMER_ID}


def race_join_event(listener: str = "hNew") -> dict[str, Any]:
    return _listener(RACE_EXPIRY_T, listener, RACE_SOURCE, RACE_GROUP_ID,
                     RACE_SEGMENT)


def race_after_data(pid: str = "race-p-after") -> dict[str, Any]:
    return _data(11, pid, RACE_SOURCE, RACE_GROUP_ID, "u0")


def race_scenario(order: str = "join_first") -> dict[str, Any]:
    """Build the same-instant race scenario.

    ``order="expiry_first"`` puts the timer-expiry callback before the new
    member join at ``t=10``; ``order="join_first"`` swaps the two events.
    """
    if order not in ("expiry_first", "join_first"):
        raise ValueError(f"unknown race order {order!r}")
    pair = (
        [race_expiry_event(), race_join_event()]
        if order == "expiry_first"
        else [race_join_event(), race_expiry_event()]
    )
    return {
        "name": f"override_expiry_vs_join_{order}",
        "description": (
            "Same timestamp (t=10) override-timer expiry and new-member "
            "join, in the explicit order " + order + "."
        ),
        "topology": demo_topology(),
        "override_interval": 8,
        "initial_upstreams": [
            {"source": RACE_SOURCE, "group": RACE_GROUP_ID,
             "port": "u0", "neighbor": "U1"},
        ],
        "events": race_prefix_events() + pair + [race_after_data()],
    }


# ---------------------------------------------------------------------------
# Upstream switch + sequenced graft acknowledgements (stale old neighbour).
# ---------------------------------------------------------------------------

def graft_switch_scenario() -> dict[str, Any]:
    from .model import MsgKind

    return {
        "name": "upstream_switch_sequenced_graft_ack",
        "description": (
            "Switch RPF from U1/u0 to U2/u1. The old neighbour's acks "
            "(old seq, and a same-new-seq frame) must not complete the new "
            "graft; data is accepted only on the current ingress."
        ),
        "topology": demo_topology(),
        "override_interval": 2.5,
        "initial_upstreams": [
            {"source": S1, "group": GRAFT_GROUP, "port": "u0", "neighbor": "U1"},
        ],
        "events": [
            _listener(0, "h1", S1, GRAFT_GROUP, "lanA"),
            _leave(1, "h1", S1, GRAFT_GROUP, "lanA"),
            _listener(2, "h1", S1, GRAFT_GROUP, "lanA"),
            # seq=1 graft is outstanding to old neighbour U1 ...
            {"t": 3, "type": "upstream_change",
             "source": S1, "group": GRAFT_GROUP, "port": "u1", "neighbor": "U2"},
            # ... the switch itself sent seq=2 to new neighbour U2.
            _msg(4, MsgKind.GRAFT_ACK, S1, GRAFT_GROUP, **{"from": "U1", "seq": 1}),
            _msg(5, MsgKind.GRAFT_ACK, S1, GRAFT_GROUP, **{"from": "U1", "seq": 2}),
            _msg(6, MsgKind.GRAFT_ACK, S1, GRAFT_GROUP, **{"from": "U2", "seq": 2}),
            _data(7, "graft-old-ingress", S1, GRAFT_GROUP, "u0"),
            _data(8, "graft-new-ingress", S1, GRAFT_GROUP, "u1"),
            _msg(9, MsgKind.GRAFT, S1, GRAFT_GROUP,
                 segment="lanA", **{"from": "RA", "seq": 77}),
        ],
    }


# ---------------------------------------------------------------------------
# Two sources sharing one group address: fully independent (S,G) state.
# ---------------------------------------------------------------------------

def two_sources_scenario() -> dict[str, Any]:
    from .model import MsgKind

    s1_timer_lanA = override_timer_id(S1, SHARED_GROUP, "lanA")
    s2_timer_lanB = override_timer_id(S2, SHARED_GROUP, "lanB")
    return {
        "name": "two_sources_one_group_independent_state",
        "description": (
            f"Sources {S1} and {S2} share group {SHARED_GROUP}; timers, "
            "forwarding lists and graft acks are keyed by (source,group)."
        ),
        "topology": demo_topology(),
        "override_interval": 5,
        "initial_upstreams": [
            {"source": S1, "group": SHARED_GROUP, "port": "u0", "neighbor": "U1"},
            {"source": S2, "group": SHARED_GROUP, "port": "u1", "neighbor": "U2"},
        ],
        "events": [
            _listener(0, "hS1", S1, SHARED_GROUP, "lanA"),
            _listener(0, "hS2", S2, SHARED_GROUP, "lanA"),
            _data(1, "s1-a", S1, SHARED_GROUP, "u0"),
            _data(1, "s2-a", S2, SHARED_GROUP, "u1"),
            _msg(2, MsgKind.PRUNE, S1, SHARED_GROUP,
                 segment="lanA", **{"from": "RA"}),
            _msg(2, MsgKind.PRUNE, S2, SHARED_GROUP,
                 segment="lanB", **{"from": "RC"}),
            _data(6, "s1-window", S1, SHARED_GROUP, "u0"),
            _data(6, "s2-window", S2, SHARED_GROUP, "u1"),
            {"t": 7, "type": "fire_timer", "timer_id": s1_timer_lanA},
            _data(7, "s1-after-prune", S1, SHARED_GROUP, "u0"),
            _data(7, "s2-after-other-prune", S2, SHARED_GROUP, "u1"),
            {"t": 8, "type": "fire_timer", "timer_id": s2_timer_lanB},
            _listener(9, "hS1b", S1, SHARED_GROUP, "lanA"),
            _msg(10, MsgKind.GRAFT_ACK, S1, SHARED_GROUP,
                 **{"from": "U2", "seq": 1}),
            _msg(11, MsgKind.GRAFT_ACK, S1, SHARED_GROUP,
                 **{"from": "U1", "seq": 1}),
            _data(12, "s1-final", S1, SHARED_GROUP, "u0"),
            _data(12, "s2-final", S2, SHARED_GROUP, "u1"),
        ],
    }


def build_demo_scenario() -> dict[str, Any]:
    """The scenario used by ``python -m mcast_replay demo``."""
    return override_revoke_scenario()


SCENARIO_BUILDERS = {
    "basic": basic_scenario,
    "override_revoke": override_revoke_scenario,
    "race_expiry_first": lambda: race_scenario("expiry_first"),
    "race_join_first": lambda: race_scenario("join_first"),
    "graft_switch": graft_switch_scenario,
    "two_sources": two_sources_scenario,
}
