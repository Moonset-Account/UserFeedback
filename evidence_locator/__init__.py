"""Evidence locator: same-origin analysis of two device tones.

Public API
----------
``build_problem(sensors, positions, durations, pulses)``
    Validate and normalise a raw record into a :class:`~.model.Problem`.
``analyse(problem)``
    Return an :class:`~.solver.Analysis` covering every ordered position pair.
``solve(sensors, positions, durations, pulses)``
    Convenience wrapper: ``analyse(build_problem(...))``.
``verify_explanation(problem, explanation)``
    Independently re-audit one witness against the raw arrival windows.

Status vocabulary
-----------------
``certain``        the two pulses are forced to one shared position;
``possible``       a shared origin is admissible but not forced;
``eliminated``     no shared origin works, though a cross-position pairing does;
``contradictory``  no position pair explains the record at all.
"""

from __future__ import annotations

from .model import (
    DIRECT,
    REFLECTION,
    InputError,
    Position,
    Problem,
    Pulse,
    Sensor,
    build_problem,
)
from .solver import (
    CERTAIN,
    CONTRADICTORY,
    ELIMINATED,
    POSSIBLE,
    Analysis,
    Explanation,
    PairVerdict,
    analyse,
    verify_explanation,
)

__version__ = "1.0.0"

__all__ = [
    "Analysis",
    "CERTAIN",
    "CONTRADICTORY",
    "DIRECT",
    "ELIMINATED",
    "Explanation",
    "InputError",
    "POSSIBLE",
    "PairVerdict",
    "Position",
    "Problem",
    "Pulse",
    "REFLECTION",
    "Sensor",
    "analyse",
    "build_problem",
    "solve",
    "verify_explanation",
]


def solve(sensors, positions, durations, pulses) -> Analysis:
    """Build and analyse a record in one call."""
    return analyse(build_problem(sensors, positions, durations, pulses))
