"""Public API for the cooling-maintenance replay verifier.

``replay`` walks a submitted maintenance order cell by cell and reports whether
it can be replayed without a thermal violation, the per-cell allocation, and
the lowest remaining thermal margin.  See ``cooling_maintenance.engine`` for
the exact allocation policy.

Example
-------
>>> from cooling_maintenance import (
...     Cabinet, CoolingUnit, MaintenanceOrder, Switch, replay,
... )
>>> order = MaintenanceOrder(
...     units=[CoolingUnit("A", {"r1": 6}), CoolingUnit("B", {"r1": 4})],
...     regions={"r1": ["A", "B"]},
...     cabinets=[Cabinet("c1", "r1", [4, 5, 6, 4], initial_margin=2)],
...     switches=[Switch("A", 1)],
...     spin_up=2,
... )
>>> result = replay(order)
>>> result.feasible
True
>>> result.min_margin
1
"""

from .cli import order_from_dict, render_text, result_to_dict
from .engine import CellAllocation, Failure, ReplayResult, replay
from .models import (
    Cabinet,
    CoolingUnit,
    MaintenanceOrder,
    ReplayInputError,
    Switch,
    default_ramp_percent,
)

__all__ = [
    "Cabinet",
    "CellAllocation",
    "CoolingUnit",
    "Failure",
    "MaintenanceOrder",
    "ReplayInputError",
    "ReplayResult",
    "Switch",
    "default_ramp_percent",
    "order_from_dict",
    "render_text",
    "replay",
    "result_to_dict",
]
