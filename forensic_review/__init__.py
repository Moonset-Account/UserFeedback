"""Forensic review library for labelled, possibly mirrored scanner point sets.

Public entry points:

* :func:`review_point_sets` -- solve the maximum same-label one-to-one pairing
  separately for chirality-preserving and mirrored calibrated axis maps.
* :class:`ReviewReport`, :class:`ClassResult`, :class:`PairMatch` -- results.
* :class:`Point`, :class:`AxisMap`, :class:`Transform` -- input and transform
  primitives.
* :mod:`forensic_review.samples` -- reproducible coplanar and off-plane samples.
"""

from .geometry import AxisMap, Point, Transform, as_fraction, coerce_points
from .review import (
    ClassResult,
    PairMatch,
    ReviewReport,
    review_point_sets,
    verify_report_against_points,
)
from .samples import (
    ForensicSample,
    all_samples,
    coplanar_sample,
    offplane_mirror_sample,
    offplane_preserved_sample,
)

__all__ = [
    "AxisMap",
    "ClassResult",
    "ForensicSample",
    "PairMatch",
    "Point",
    "ReviewReport",
    "Transform",
    "all_samples",
    "as_fraction",
    "coerce_points",
    "coplanar_sample",
    "offplane_mirror_sample",
    "offplane_preserved_sample",
    "review_point_sets",
    "verify_report_against_points",
]

__version__ = "1.0.0"
