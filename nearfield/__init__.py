"""Near-field identity verification: conservative distance determination.

Public entry point: :func:`nearfield.assess_nearfield`.

The package only depends on the Python standard library and performs all
distance arithmetic with :class:`fractions.Fraction` so that integer tick
readings and rational calibration boundaries are handled exactly and
boundary equality (distance == admission radius) counts as inside.
"""

from .core import (
    DistanceReport,
    Interval,
    RadiusRelation,
    TickPair,
    Verdict,
    assess_nearfield,
    candidate_elapsed_ticks,
    merge_intervals,
    project_wrap_combo,
    to_fraction,
)

__all__ = [
    "DistanceReport",
    "Interval",
    "RadiusRelation",
    "TickPair",
    "Verdict",
    "assess_nearfield",
    "candidate_elapsed_ticks",
    "merge_intervals",
    "project_wrap_combo",
    "to_fraction",
]

__version__ = "1.0.0"
