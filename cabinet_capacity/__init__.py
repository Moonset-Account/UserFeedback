"""Offline cabinet capacity model for dual-power server additions.

Public API
----------
``build_model(data)``
    Validate a raw input document dict and return a ``CabinetModel``.
``load_input(path)``
    Load and JSON-parse an input document from disk.
``evaluate_placement(model, placement, state_id=...)``
    Evaluate one concrete socket placement across all scenarios/states.
``find_best_arrangement(data_or_model, ...)``
    Exact search for the maximum-device phase/socket arrangement that stays
    within every phase and neutral limit under every listed failure combo.
``ModelError`` / ``PlacementError``
    Input and placement validation errors.

The package is stdlib-only and fully offline.
"""

from __future__ import annotations

from .evaluate import (
    CaseReport,
    ConductorReport,
    Evaluation,
    OrderContribution,
    PlacementError,
    evaluate_placement,
    normalize_placement,
)
from .model import CabinetModel, Device, ModelError, Scenario, Socket, build_model, load_input
from .phasors import PhasorError, parse_phasor, rotation_matrix
from .search import Candidate, SearchConfig, SearchResult, find_best_arrangement

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "build_model",
    "load_input",
    "CabinetModel",
    "Socket",
    "Device",
    "Scenario",
    "ModelError",
    "PhasorError",
    "PlacementError",
    "parse_phasor",
    "rotation_matrix",
    "evaluate_placement",
    "normalize_placement",
    "Evaluation",
    "CaseReport",
    "ConductorReport",
    "OrderContribution",
    "find_best_arrangement",
    "SearchResult",
    "SearchConfig",
    "Candidate",
]
