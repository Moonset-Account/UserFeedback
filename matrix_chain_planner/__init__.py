"""Small matrix-chain planner with layout, buffer-liveness and memory peak.

Public API entry points::

    from matrix_chain_planner import (
        Layout, MatrixInput, KernelSpec, CostWeights, PlanRequest,
        find_plan, plan_chain, evaluate_choice,
        mac_min_cost, build_mac_optimal_trees, render_parenthesization,
        best_for_split_tree, enumerate_plans,
        Plan, PlanResult, MemoryTable, NoFeasiblePlanError,
    )

The planner enumerates parenthesizations plus scheduling/layout/kernel
decisions and returns the lexicographically optimal feasible plan under the
memory cap: first minimum weighted cost (MACs + copies), then minimum peak
memory.  Every plan carries a segment-by-segment buffer birth/death table
that can be replayed independently (``plan.memory_table.replay()``).
"""

from .chain import (
    LeafChoice,
    NodeChoice,
    SplitLeaf,
    SplitNode,
    TreeChoice,
    all_mac_optimal_splits,
    build_mac_optimal_trees,
    expand_choices,
    iter_all_choices,
    iter_split_trees,
    mac_dp,
    mac_min_cost,
    render_parenthesization,
    tree_macs,
)
from .compile import Action, ValueRef, compile_choice, candidate_key
from .memory import (
    BufferEvent,
    BufferLifecycle,
    DeathEvent,
    MemoryTable,
    ReplayResult,
    SegmentRecord,
    build_memory_table,
    replay_segments,
)
from .model import (
    CostWeights,
    KernelSpec,
    Layout,
    LayoutTriple,
    MatrixInput,
    PlanRequest,
)
from .planner import (
    best_for_split_tree,
    enumerate_plans,
    evaluate_choice,
    find_plan,
    plan_chain,
    plans_for_split_tree,
)
from .result import NoFeasiblePlanError, Plan, PlanResult, StepInfo, render_plan

__version__ = "1.0.0"

__all__ = [
    # model
    "Layout", "LayoutTriple", "MatrixInput", "KernelSpec", "CostWeights",
    "PlanRequest",
    # chain DP / enumeration
    "mac_dp", "mac_min_cost", "all_mac_optimal_splits",
    "build_mac_optimal_trees", "render_parenthesization", "tree_macs",
    "iter_split_trees", "iter_all_choices", "expand_choices",
    "SplitLeaf", "SplitNode", "LeafChoice", "NodeChoice", "TreeChoice",
    # compilation / memory
    "compile_choice", "candidate_key", "Action", "ValueRef",
    "MemoryTable", "SegmentRecord", "BufferEvent", "DeathEvent",
    "BufferLifecycle", "ReplayResult", "build_memory_table", "replay_segments",
    # planning
    "find_plan", "plan_chain", "evaluate_choice", "best_for_split_tree",
    "plans_for_split_tree", "enumerate_plans",
    # results / errors
    "Plan", "PlanResult", "StepInfo", "NoFeasiblePlanError", "render_plan",
    "__version__",
]
