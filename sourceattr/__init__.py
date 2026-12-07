"""sourceattr -- source-attribution of variable-rate archived sample copies.

Public API
----------
* :func:`attribute`               -- exhaustive search of consistent replays
* :func:`replay`                  -- synthesise a copy from one explanation
* :func:`positions`               -- exact rational positions of a replay
* :func:`ambiguous_pair`          -- two distinct replays when ambiguous
* :class:`Explanation`            -- (phase, piecewise steps, positions)
* :class:`DisputedReference`      -- per-index original-band citations
* :class:`AttributionResult`      -- explanations + disputed references
* :class:`AttributionError`       -- invalid input / out-of-band replay
* :func:`round_value`             -- exact integer rounding of a Fraction
"""

from .core import (
    AttributionError,
    AttributionResult,
    DisputedReference,
    Explanation,
    ambiguous_pair,
    attribute,
    positions,
    replay,
)
from .rounding import ROUNDERS, Rounding, round_value

__all__ = [
    "AttributionError",
    "AttributionResult",
    "DisputedReference",
    "Explanation",
    "ROUNDERS",
    "Rounding",
    "ambiguous_pair",
    "attribute",
    "positions",
    "replay",
    "round_value",
]

__version__ = "1.0.0"
