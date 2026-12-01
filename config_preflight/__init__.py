"""Exact configuration release preflight and evaluation.

Public API:

* :func:`preflight` / :func:`evaluate_config` -- evaluate a spec mapping.
* :class:`ConfigSpec` -- parsed specification.
* :class:`PreflightReport` -- structured result with ``to_dict``/``to_json``.
* :class:`UnitRegistry` and :func:`parse_rational` -- exact units/rationals.
* Exceptions: :class:`SpecError`, :class:`UnitError`, :class:`ConfigPreflightError`.
"""

from .errors import ConfigPreflightError, SpecError, UnitError
from .model import (
    MAX_PARAMETERS,
    ConfigSpec,
    EquationSpec,
    ParameterSpec,
    RangeSpec,
    ServiceSpec,
    parse_quantity,
)
from .preflight import evaluate_config, preflight, switch_assignments
from .report import PreflightReport
from .solver import (
    INFEASIBLE,
    MULTIPLE,
    UNIQUE,
    Analysis,
    LinearConstraint,
    Projection,
    TwoValueWitness,
    analyze,
    find_assignment,
    is_feasible,
    project_parameter,
)
from .units import UnitRegistry, parse_rational

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "ConfigPreflightError",
    "SpecError",
    "UnitError",
    "ConfigSpec",
    "ParameterSpec",
    "EquationSpec",
    "RangeSpec",
    "ServiceSpec",
    "MAX_PARAMETERS",
    "preflight",
    "evaluate_config",
    "switch_assignments",
    "PreflightReport",
    "UnitRegistry",
    "parse_rational",
    "parse_quantity",
    "LinearConstraint",
    "Projection",
    "Analysis",
    "TwoValueWitness",
    "analyze",
    "is_feasible",
    "project_parameter",
    "find_assignment",
    "UNIQUE",
    "INFEASIBLE",
    "MULTIPLE",
]
