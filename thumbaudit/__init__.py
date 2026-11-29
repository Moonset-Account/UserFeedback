"""Offline acceptance auditor for thumbnail caches on a shared workstation.

Public API::

    from thumbaudit import (
        Scenario, Thumbnail, Session, Window, CacheEntry, Grant,
        ThumbnailArrival, Redact, Rename, LockScreen, UnlockScreen,
        replay, verify, load_scenario, scenario_from_dict,
        render_report, result_to_json,
        AuditValidationError, ScenarioFormatError,
    )

The module is strictly offline and deterministic: it never touches the
network, the real workstation, or any credential material.  All timestamps
are synthetic integer ticks with half-open intervals.
"""

from .errors import AuditValidationError, ScenarioFormatError
from .model import (
    SENSITIVITIES,
    CacheEntry,
    Event,
    Grant,
    LockScreen,
    Redact,
    Rename,
    Session,
    Thumbnail,
    ThumbnailArrival,
    UnlockScreen,
    Window,
)
from .replay import CacheObservation, Leak, ReplayResult, replay
from .report import hidden_reasons, render_report, result_to_json
from .scenario import Scenario, load_scenario, scenario_from_dict
from .verify import VerificationFailure, VerificationResult, verify

__all__ = [
    "SENSITIVITIES",
    "AuditValidationError",
    "CacheEntry",
    "CacheObservation",
    "Event",
    "Grant",
    "Leak",
    "LockScreen",
    "Redact",
    "Rename",
    "ReplayResult",
    "Scenario",
    "ScenarioFormatError",
    "Session",
    "Thumbnail",
    "ThumbnailArrival",
    "UnlockScreen",
    "VerificationFailure",
    "VerificationResult",
    "Window",
    "hidden_reasons",
    "load_scenario",
    "render_report",
    "replay",
    "result_to_json",
    "scenario_from_dict",
    "verify",
]

__version__ = "1.0.0"
