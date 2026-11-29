"""Exact weighted-ratio aggregation: merge planning, replay, and rounding.

Public API
----------
:class:`Partition`
    A local ``(weighted_sum, weight)`` record whose value is the exact
    rational ``weighted_sum / weight``.
:func:`plan_group` / :func:`plan_merges`
    Enumerate every binary merge tree, verify each node exactly, and return
    the cheapest legal :class:`Plan` -- or an :class:`UndefinedGroup` when the
    group has no defined value.
:func:`enumerate_merge_trees`, :func:`tree_is_adjacent`, :func:`tree_leaves`
    Tree helpers.
:func:`replay_group` / :func:`replay_plan`
    Re-execute a plan from raw inputs and verify every invariant.
:func:`reference_aggregate`
    The arbitrary-precision row-by-row ground truth ``sum(s) / sum(w)``.
:func:`round_to_grid`, :func:`normalize`, :func:`signed_bit_width`,
:func:`ratio_width`
    Exact arithmetic and width rules.

Errors
------
:class:`RatioError`, :class:`ZeroWeightError`, :class:`RoundingError`,
:class:`PairingError`, :class:`NoPlanError`, :class:`ReplayError`.
"""

from .plan import (
    NodePlan,
    NoPlanError,
    PairingError,
    Partition,
    Plan,
    UndefinedGroup,
    enumerate_merge_trees,
    plan_group,
    plan_merges,
    plan_to_dict,
    tree_depth,
    tree_is_adjacent,
    tree_leaves,
)
from .ratio import (
    ROUNDING_MODES,
    RatioError,
    RoundingError,
    ZeroWeightError,
    normalize,
    ratio_value,
    ratio_width,
    round_to_grid,
    signed_bit_width,
)
from .replay import (
    ReplayError,
    ReplayNode,
    ReplayResult,
    ZeroWeightReference,
    reference_aggregate,
    replay_group,
    replay_plan,
)

__all__ = [
    # records
    "Partition",
    "NodePlan",
    "Plan",
    "UndefinedGroup",
    # planning
    "plan_group",
    "plan_merges",
    "plan_to_dict",
    "enumerate_merge_trees",
    "tree_is_adjacent",
    "tree_leaves",
    "tree_depth",
    # replay
    "replay_group",
    "replay_plan",
    "reference_aggregate",
    "ReplayResult",
    "ReplayNode",
    # arithmetic
    "normalize",
    "ratio_value",
    "ratio_width",
    "signed_bit_width",
    "round_to_grid",
    "ROUNDING_MODES",
    # errors
    "RatioError",
    "ZeroWeightError",
    "RoundingError",
    "PairingError",
    "NoPlanError",
    "ReplayError",
    "ZeroWeightReference",
]

__version__ = "1.0.0"
