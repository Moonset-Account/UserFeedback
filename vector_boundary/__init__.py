"""vector_boundary -- exact vector boundary publishing library.

The library solves the constrained ring-simplification problem described in
the task: given a closed integer-coordinate ring (the detailed boundary of a
confidential/forbidden zone), inner hole rings, mandatory public passages,
authorized observation points and a vertex budget, enumerate *all* legal
subsequence simplifications and publish the unique version that minimises
the additionally covered area, breaking ties by vertex index.

Public API
----------
publish_boundary
    Main entry point; returns a :class:`PublishResult`.
enumerate_candidates
    Exhaustive candidate enumeration with per-candidate legality reports.
Passage
    Mandatory public corridor polyline.
PublishResult / Candidate / PassageReport
    Result data types.
NoLegalPublicationError
    Raised when no candidate satisfies every constraint.

Geometry helpers (exact integer/rational predicates) are available from
:mod:`vector_boundary.geometry` and connectivity probes from
:mod:`vector_boundary.connectivity`.
"""

from .connectivity import check_passage, lattice_connected, point_public, point_in_solid
from .model import (
    Candidate,
    Passage,
    PassageReport,
    PublishResult,
)
from .solver import NoLegalPublicationError, enumerate_candidates, publish_boundary

__version__ = "1.0.0"

__all__ = [
    "publish_boundary",
    "enumerate_candidates",
    "NoLegalPublicationError",
    "Passage",
    "PassageReport",
    "Candidate",
    "PublishResult",
    "check_passage",
    "lattice_connected",
    "point_public",
    "point_in_solid",
    "__version__",
]
