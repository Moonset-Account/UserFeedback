"""Secure firmware update planner.

The simulator models two trust databases:

* an *allow* database of permitted image digests / trusted issuer ids, and
* a *revocation* database of revoked image digests / revoked issuer ids.

Each update package atomically replaces or appends exactly one of those two
databases.  The planner searches for an installation ordering that keeps at
least one recovery image bootable at every step while guaranteeing that a
designated legacy image stays rejected once it has first been isolated.

Only synthetic, in-memory data is used: no cryptographic operations and no
network access are performed.
"""

from .model import (
    DatabaseState,
    EntrySet,
    Image,
    Package,
)
from .planner import (
    BootDecision,
    NoFeasibleOrderError,
    PathResult,
    PlanResult,
    StepReport,
    evaluate_bootability,
    find_installation_order,
    render_report,
)

__all__ = [
    "BootDecision",
    "DatabaseState",
    "EntrySet",
    "Image",
    "NoFeasibleOrderError",
    "Package",
    "PathResult",
    "PlanResult",
    "StepReport",
    "evaluate_bootability",
    "find_installation_order",
    "render_report",
]
