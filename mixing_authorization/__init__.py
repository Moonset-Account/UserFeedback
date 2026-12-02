"""Exact rational mixing authorization for hearing-recording releases.

The package decides whether requested speaker combinations can be recovered
from recorded device rows and whether every published channel, and every
rational remix of published channels, lies in the licensed permission span.
It also evaluates rational switch boundaries between sample-grid cells.

Quick start::

    from mixing_authorization import authorize_mix

    report = authorize_mix(
        matrix=[[1, 0], [0, 1]],       # two microphone rows
        allowed=[[1, -1]],             # only A - B is licensed
        requests=[{"id": "ab", "combination": [1, -1]}],
    )
    assert report.published_request_ids == ("ab",)
    verdict = report.verdict("ab")
    assert verdict.mix_coefficients == (1, -1)

No third-party packages are required; Python 3.11 standard library is enough.
"""

from __future__ import annotations

from .engine import authorize, authorize_mix, check_remix_safety
from .model import (
    BoundarySpec,
    MixSegment,
    TimelineReport,
    VoiceRequest,
)
from .rational_linalg import (
    Fraction,
    as_matrix,
    as_vector,
    is_in_row_space,
    null_space_basis,
    orthogonal_obstruction,
    row_space_basis,
    solve_row_combination,
    to_fraction,
)

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "Fraction",
    "authorize",
    "authorize_mix",
    "check_remix_safety",
    "BoundarySpec",
    "MixSegment",
    "TimelineReport",
    "VoiceRequest",
    "as_matrix",
    "as_vector",
    "is_in_row_space",
    "null_space_basis",
    "orthogonal_obstruction",
    "row_space_basis",
    "solve_row_combination",
    "to_fraction",
]
