"""Sealed-box evidence reconciliation.

Public API
----------
Input model (all masses are integers in the smallest scale unit):

* :class:`evidence_recon.models.Scale`       -- bias range(s) and precision
* :class:`evidence_recon.models.Tare`        -- effective empty-box mass
* :class:`evidence_recon.models.KnownItemMass` -- single-item weighings
* :class:`evidence_recon.models.Weighing`    -- one gross reading
* :class:`evidence_recon.models.Leg`         -- one in/out hand-over action
* :class:`evidence_recon.models.Chain`       -- one box's hand-over chain
* :class:`evidence_recon.models.Scenario`    -- the whole record set
* :class:`evidence_recon.models.ModelError`  -- malformed input

Analysis:

* :func:`evidence_recon.check`          -- is the joint record set feasible?
                                           if not, which records and legs
                                           trigger the conflict
* :func:`evidence_recon.evaluate_event` -- for one specified exit-and-return
                                           of one item: NECESSARY /
                                           POSSIBLE / IMPOSSIBLE
* :func:`evidence_recon.find_solution`  -- one explicit consistent assignment

See ``README.md`` for the measurement model and worked examples.
"""

from .analysis import (
    INFEASIBLE,
    IMPOSSIBLE,
    NECESSARY,
    POSSIBLE,
    ConflictReport,
    EventVerdict,
    Solution,
    check,
    evaluate_event,
    find_solution,
)
from .models import (
    DIRECTIONS,
    IN,
    OUT,
    Chain,
    KnownItemMass,
    Leg,
    ModelError,
    Scale,
    Scenario,
    Tare,
    Weighing,
)
from .io import scenario_from_dict, scenario_to_dict
from .solver import SolverLimit

__all__ = [
    "IN",
    "OUT",
    "DIRECTIONS",
    "Scale",
    "Tare",
    "KnownItemMass",
    "Weighing",
    "Leg",
    "Chain",
    "Scenario",
    "ModelError",
    "SolverLimit",
    "NECESSARY",
    "POSSIBLE",
    "IMPOSSIBLE",
    "INFEASIBLE",
    "EventVerdict",
    "ConflictReport",
    "Solution",
    "check",
    "evaluate_event",
    "find_solution",
    "scenario_from_dict",
    "scenario_to_dict",
]

__version__ = "1.0.0"
