"""Synthetic hardware trajectory acceptance checker for microphone privacy lights.

The package models a conference terminal review rule: before the microphone
actually starts sampling, the physical privacy light must already have been
continuously lit for a required lead time, and it must stay lit for a required
tail time after sampling stops.

Only synthetic trajectories are processed.  Every component has an integer
delay interval; within one acceptance run the *same* fixed delay is used for
all edges of that component.  Pulses shorter than a debounce threshold are
revoked, and the two light paths combine as "the brighter one wins"
(union of lit intervals for binary brightness).
"""

from .intervals import (
    merge_intervals,
    intersect_interval_sets,
    subtract_interval_sets,
    intervals_length,
)
from .signals import (
    delay_edges,
    debounce_edges,
    edges_to_intervals,
    apply_hold,
    signal_path_intervals,
    effective_light_intervals,
    real_sampling_intervals,
    light_value_at,
    SimulationResult,
    simulate,
)
from .verifier import (
    DelayInterval,
    AcceptanceSpec,
    Violation,
    VerificationResult,
    validate_trajectory,
    check_ordering,
    verify,
    conservative_gap_analysis,
    enumerate_assignments,
    COMPONENTS,
)

__all__ = [
    "merge_intervals",
    "intersect_interval_sets",
    "subtract_interval_sets",
    "intervals_length",
    "delay_edges",
    "debounce_edges",
    "edges_to_intervals",
    "apply_hold",
    "signal_path_intervals",
    "effective_light_intervals",
    "real_sampling_intervals",
    "light_value_at",
    "SimulationResult",
    "simulate",
    "DelayInterval",
    "AcceptanceSpec",
    "Violation",
    "VerificationResult",
    "validate_trajectory",
    "check_ordering",
    "verify",
    "conservative_gap_analysis",
    "enumerate_assignments",
    "COMPONENTS",
]
