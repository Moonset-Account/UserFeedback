"""External-sort merge-tree execution planner.

Public API::

    from external_plan import InitialRun, plan_merges, recompute_plan

    plan = plan_merges(
        runs=[InitialRun(counts={1: 4, 2: 1}), ...],
        fan_in=4,
        temp_peak_bytes=64 * 1024,
    )
    print(plan.total_bytes, plan.peak_temp_bytes)
    report = recompute_plan(plan)
    assert report.ok

The planner exhaustively searches all merge trees and concrete execution
orders for at most ten initial runs under a per-merge fan-in and a temporary
disk peak, pricing segments by the actual RLE-encoded byte length of their
per-key counts.
"""

from .codec import (
    DEFAULT_CODEC,
    VarintRLECodec,
    decode_rle,
    encode_rle,
    rle_encoded_size,
    uvarint,
)
from .model import (
    ExecutionPlan,
    InitialRun,
    InfeasiblePlanError,
    MergeStep,
    TreeNode,
)
from .planner import MAX_INITIAL_RUNS, coerce_runs, plan_merges
from .verify import AuditReport, recompute_plan

__all__ = [
    "DEFAULT_CODEC",
    "MAX_INITIAL_RUNS",
    "AuditReport",
    "ExecutionPlan",
    "InitialRun",
    "InfeasiblePlanError",
    "MergeStep",
    "TreeNode",
    "VarintRLECodec",
    "coerce_runs",
    "decode_rle",
    "encode_rle",
    "plan_merges",
    "rle_encoded_size",
    "recompute_plan",
    "uvarint",
]

__version__ = "1.0.0"
