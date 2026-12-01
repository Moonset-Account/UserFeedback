"""mcast_replay -- deterministic replay bench for source-based multicast trees.

Public API::

    from mcast_replay import (
        ReplayBench, Topology, PortSpec, SegmentSpec, Trace, ReplayResult,
        run_scenario, load_scenario, build_demo_scenario,
        race_scenario, graft_switch_scenario, two_sources_scenario,
        basic_scenario, override_timer_id, ScenarioError,
    )

Run a JSON scenario from the command line::

    python -m mcast_replay run examples/race_join_first.json
    python -m mcast_replay demo
"""

from .model import (
    EventType,
    MsgKind,
    PruneStatus,
    ReplayResult,
    ScenarioError,
    SegmentSpec,
    PortSpec,
    TimerRecord,
    Topology,
    Trace,
    TraceKind,
    UpstreamPhase,
    override_timer_id,
)
from .engine import ReplayBench, load_scenario, run_scenario
from .scenarios import (
    basic_scenario,
    build_demo_scenario,
    graft_switch_scenario,
    override_revoke_scenario,
    race_scenario,
    two_sources_scenario,
    demo_topology,
    SCENARIO_BUILDERS,
)

__all__ = [
    "ReplayBench",
    "ReplayResult",
    "Topology",
    "PortSpec",
    "SegmentSpec",
    "Trace",
    "TraceKind",
    "EventType",
    "MsgKind",
    "PruneStatus",
    "UpstreamPhase",
    "TimerRecord",
    "ScenarioError",
    "override_timer_id",
    "run_scenario",
    "load_scenario",
    "basic_scenario",
    "build_demo_scenario",
    "graft_switch_scenario",
    "override_revoke_scenario",
    "race_scenario",
    "two_sources_scenario",
    "demo_topology",
    "SCENARIO_BUILDERS",
    "__version__",
]

__version__ = "1.0.0"
