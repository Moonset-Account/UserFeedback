"""noise_table —— 有限公平随机位驱动的离散噪声决策树构造与验收库。

公开 API 速览::

    from noise_table import (
        Spec, make_spec, build_plan, exact_optimize, heuristic_optimize,
        brute_force_optimal, verify_tree, accept_plan, simulate_tree,
        Leaf, Node, tree_to_dict, tree_from_dict, InfeasibleSpecError,
    )

典型用法::

    spec = make_spec(counts=[1, 6], max_depth=3, tolerances="0")
    plan = build_plan(spec)                 # 小深度自动走精确最优 DP
    print(plan.cost, plan.probabilities)   # 2  [1/7, 6/7]
    report = plan.verify(simulate=True)     # 独立验收 + 合成仿真
    assert report.accepted

仅使用 Python 标准库；所有概率与成本均为 :class:`fractions.Fraction` 精确值。
"""

from .accept import (
    CategoryReport,
    VerificationReport,
    accept,
    accept_plan,
    run_simulation_checks,
    verify_tree,
)
from .optimize import (
    OptimizationResult,
    Plan,
    RetryAnalysis,
    analyze_retry_requirement,
    brute_force_optimal,
    build_plan,
    candidate_vectors,
    construct,
    exact_optimize,
    exact_optimal,
    exact_rare_probability,
    estimate_exact_work,
    feasible_count_vectors,
    heuristic_optimize,
    heuristic_plan,
    optimal_cost,
)
from .spec import InfeasibleSpecError, Spec, make_spec, to_fraction
from .tree import (
    Leaf,
    Node,
    SimulationResult,
    Tree,
    compute_metrics,
    make_random_bit_source,
    pack_greedy,
    sample_tree,
    simulate_tree,
    tree_depth,
    tree_from_dict,
    tree_to_dict,
)

__version__ = "1.0.0"

__all__ = [
    # spec
    "Spec",
    "make_spec",
    "to_fraction",
    "InfeasibleSpecError",
    # tree
    "Leaf",
    "Node",
    "Tree",
    "compute_metrics",
    "pack_greedy",
    "tree_to_dict",
    "tree_from_dict",
    "tree_depth",
    "sample_tree",
    "simulate_tree",
    "make_random_bit_source",
    "SimulationResult",
    # optimize
    "Plan",
    "OptimizationResult",
    "build_plan",
    "construct",
    "exact_optimize",
    "exact_optimal",
    "heuristic_optimize",
    "heuristic_plan",
    "brute_force_optimal",
    "feasible_count_vectors",
    "candidate_vectors",
    "estimate_exact_work",
    "analyze_retry_requirement",
    "RetryAnalysis",
    "exact_rare_probability",
    "optimal_cost",
    # accept
    "verify_tree",
    "accept_plan",
    "accept",
    "run_simulation_checks",
    "VerificationReport",
    "CategoryReport",
    "build_tree",
    "check_tree",
    "__version__",
]

# 直观别名：构造入口返回带 .tree 的 Plan；验收入口接收裸树或 Plan。
build_tree = build_plan
check_tree = verify_tree
