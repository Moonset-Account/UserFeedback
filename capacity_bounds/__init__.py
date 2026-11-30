"""Capacity determination library for SRE disaster-recovery drills.

Public API:
    Route, Request, Scenario, Observation  -- input model
    replay                                 -- per-scenario allocation replay
    ScenarioReplay                         -- replay outcome
    analyze                                -- replay + exact success-rate bounds
    AnalysisResult, BoundCertificate       -- analysis outcomes
    MAX_SCENARIOS                          -- 8 (spec limit)
"""
from .analysis import (
    MAX_SCENARIOS,
    AnalysisResult,
    BoundCertificate,
    analyze,
)
from .models import Observation, Request, Route, Scenario, as_fraction
from .replay import ScenarioReplay, replay

__all__ = [
    "MAX_SCENARIOS",
    "AnalysisResult",
    "BoundCertificate",
    "Observation",
    "Request",
    "Route",
    "Scenario",
    "ScenarioReplay",
    "analyze",
    "as_fraction",
    "replay",
]
