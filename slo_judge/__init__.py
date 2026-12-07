"""slo_judge: sampling-aware SLO quantile bucket bounds.

The library turns per-window retained buckets, omitted-request bucket ranges,
and cross-window retransmission IDs into deduplicated request domains.  It then
computes the earliest and latest possible nearest-rank quantile buckets, builds
a feasible bucket assignment for each bound, and classifies the SLO as
guaranteed meet, guaranteed breach, or insufficient sampling.
"""

from __future__ import annotations

from .buckets import BucketGrid, BucketRange, DelayBucket
from .domains import RequestDomain, build_request_domains, merge_domains_by_id
from .errors import (
    CountMismatchError,
    EmptyPopulationError,
    InconsistentConstraintsError,
    InfeasibleAssignmentError,
    InvalidInputError,
    SLOJudgeError,
)
from .model import (
    FeasibleAssignment,
    Observation,
    OmittedRequest,
    QuantileBounds,
    SLOAssessment,
    SLOVerdict,
    TimeWindow,
)
from .pipeline import domains_from_dict, solve_dict, solve_windows, windows_from_dict
from .quantile import (
    compute_quantile_bounds,
    construct_endpoint_assignment,
    normalize_quantile,
    order_statistic,
    quantile_bucket_bounds,
    quantile_rank,
)
from .slo import assess_domains, classify_bounds

__version__ = "1.0.0"

__all__ = [
    "BucketGrid",
    "BucketRange",
    "CountMismatchError",
    "DelayBucket",
    "EmptyPopulationError",
    "FeasibleAssignment",
    "InconsistentConstraintsError",
    "InfeasibleAssignmentError",
    "InvalidInputError",
    "Observation",
    "OmittedRequest",
    "QuantileBounds",
    "RequestDomain",
    "SLOAssessment",
    "SLOJudgeError",
    "SLOVerdict",
    "TimeWindow",
    "__version__",
    "assess_domains",
    "build_request_domains",
    "classify_bounds",
    "compute_quantile_bounds",
    "construct_endpoint_assignment",
    "domains_from_dict",
    "merge_domains_by_id",
    "normalize_quantile",
    "order_statistic",
    "quantile_bucket_bounds",
    "quantile_rank",
    "solve_dict",
    "solve_windows",
    "windows_from_dict",
]
