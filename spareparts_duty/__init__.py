"""Multi-site shared cold-spare duty-plan verification.

Public API
----------
:func:`spareparts_duty.verify`
    Validate a :class:`~spareparts_duty.Scenario` and produce a
    :class:`~spareparts_duty.VerificationReport`.
:func:`spareparts_duty.parts_on_hand_at`
    Actual immediately-available parts per site at an instant, where in-transit
    parts are counted nowhere.
:func:`spareparts_duty.ledger_claims_at`
    The raw per-ledger claims at an instant, which may double-count a part that
    is in transit.
:func:`spareparts_duty.independent_coverage`
    How many parts a single area would count if it ignored the others.
:func:`spareparts_duty.load_scenario`
    Load a scenario from JSON.

The full documentation lives in the package README.
"""

from __future__ import annotations

from .engine import (
    availability_intervals,
    distance_between,
    independent_coverage,
    ledger_claims_at,
    parts_on_hand_at,
    travel_hours,
    verify,
)
from .errors import ScenarioError
from .loader import load_scenario, scenario_from_dict
from .model import (
    BorrowLink,
    Part,
    Qualification,
    Scenario,
    ServiceArea,
    ServiceWindow,
    Site,
    TransferReceipt,
)
from .results import (
    AreaCoverage,
    AssignedPart,
    Exclusion,
    VerificationReport,
    WindowReport,
    format_report,
)
from .validation import validate

__version__ = "1.0.0"

__all__ = [
    "AreaCoverage",
    "AssignedPart",
    "BorrowLink",
    "Exclusion",
    "Part",
    "Qualification",
    "Scenario",
    "ScenarioError",
    "ServiceArea",
    "ServiceWindow",
    "Site",
    "TransferReceipt",
    "VerificationReport",
    "WindowReport",
    "availability_intervals",
    "distance_between",
    "format_report",
    "independent_coverage",
    "ledger_claims_at",
    "load_scenario",
    "parts_on_hand_at",
    "scenario_from_dict",
    "travel_hours",
    "validate",
    "verify",
]
