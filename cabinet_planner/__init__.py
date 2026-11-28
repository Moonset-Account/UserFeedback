"""Shortest safe power-lead re-wiring planner for dual-supply appliance rooms.

Public API (see README)::

    from cabinet_planner import parse_scenario, plan, SearchStatus
    scenario = parse_scenario(json_mapping)
    result = plan(scenario)
    result.status, result.moves, result.slots, result.tightest()
"""

from .loads import LoadValueError, format_quantity
from .model import (
    Appliance,
    EndPair,
    Feeder,
    Scenario,
    ScenarioError,
    Socket,
    load_scenario,
    parse_scenario,
)
from .planner import (
    Headroom,
    Move,
    PlanResult,
    SearchStatus,
    SlotLoad,
    check_slot,
    plan,
    slot_headroom,
    slot_load,
    start_wiring,
    target_wiring,
    wiring_as_dicts,
    wiring_as_mapping,
)
from .report import (
    format_fault_replay,
    format_headroom_table,
    format_plan,
    headroom_rows,
)

__version__ = "1.0.0"

__all__ = [
    "Appliance",
    "EndPair",
    "Feeder",
    "Headroom",
    "LoadValueError",
    "Move",
    "PlanResult",
    "Scenario",
    "ScenarioError",
    "SearchStatus",
    "SlotLoad",
    "Socket",
    "check_slot",
    "format_fault_replay",
    "format_headroom_table",
    "format_plan",
    "format_quantity",
    "headroom_rows",
    "load_scenario",
    "parse_scenario",
    "plan",
    "slot_headroom",
    "slot_load",
    "start_wiring",
    "target_wiring",
    "wiring_as_dicts",
    "wiring_as_mapping",
]
