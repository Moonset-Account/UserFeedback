"""Weight version management and offline transfer-cost planning.

Public API
----------
Manager (online, per pipeline stage):
    WeightVersionManager, VersionManagerError,
    UnknownMicrobatchError, MicrobatchStateError

Planner (offline, over a known trace):
    WRITE, READ, write, read, plan_transfers, Plan, Step

Replay/audit:
    replay_plan, ReplayReport, ReadObservation
"""

from .manager import (
    MicrobatchStateError,
    UnknownMicrobatchError,
    VersionManagerError,
    WeightVersionManager,
)
from .planner import (
    READ,
    WRITE,
    Plan,
    Step,
    plan_transfers,
    read,
    write,
)
from .replay import ReadObservation, ReplayReport, replay_plan

__all__ = [
    "WeightVersionManager",
    "VersionManagerError",
    "UnknownMicrobatchError",
    "MicrobatchStateError",
    "WRITE",
    "READ",
    "write",
    "read",
    "plan_transfers",
    "Plan",
    "Step",
    "replay_plan",
    "ReplayReport",
    "ReadObservation",
]
