"""构造与验收库的“验收”一侧：独立复核树、误差与成本，并可选合成仿真。

验收全部基于实际遍历与精确分数断言；仿真只使用本地确定性合成公平位。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Optional

from .optimize import Plan
from .spec import Spec
from .tree import (
    Leaf,
    Node,
    SimulationResult,
    Tree,
    compute_metrics,
    simulate_tree,
    tree_depth,
)


@dataclass
class CategoryReport:
    index: int
    target: Fraction
    tolerance: Fraction
    actual: Fraction
    absolute_error: Fraction
    within_tolerance: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "target": str(self.target),
            "tolerance": str(self.tolerance),
            "actual": str(self.actual),
            "absolute_error": str(self.absolute_error),
            "within_tolerance": self.within_tolerance,
        }


@dataclass
class VerificationReport:
    accepted: bool
    structural_ok: bool
    depth_ok: bool
    kraft_ok: bool
    acceptance_positive: bool
    no_unknown_labels: bool
    issues: list[str]
    categories: list[CategoryReport]
    errors_satisfied: bool
    metrics: Any  # TreeMetrics
    cost_matches_plan: Optional[bool] = None
    simulation: Optional[SimulationResult] = None
    simulation_checks: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "structural_ok": self.structural_ok,
            "depth_ok": self.depth_ok,
            "kraft_ok": self.kraft_ok,
            "acceptance_positive": self.acceptance_positive,
            "no_unknown_labels": self.no_unknown_labels,
            "issues": self.issues,
            "errors_satisfied": self.errors_satisfied,
            "categories": [c.to_dict() for c in self.categories],
            "cost_matches_plan": self.cost_matches_plan,
            "cost_recomputed": str(self.metrics.expected_bits),
            "cost_K": self.metrics.K,
            "cost_N": self.metrics.N,
            "max_depth_seen": self.metrics.max_depth_seen,
            "simulation": (
                {
                    "samples": self.simulation.samples,
                    "category_counts": self.simulation.category_counts,
                    "total_bits": self.simulation.total_bits,
                    "attempts": self.simulation.attempts,
                    "retry_attempts": self.simulation.retry_attempts,
                    "empirical_probabilities": [
                        str(p) for p in self.simulation.empirical_probabilities
                    ],
                    "empirical_bits_per_output": str(
                        self.simulation.empirical_bits_per_output
                    ),
                    "checks": self.simulation_checks,
                }
                if self.simulation is not None
                else None
            ),
        }

    def summary(self) -> str:
        lines = [f"accepted={self.accepted} structural={self.structural_ok} "
                 f"errors={self.errors_satisfied} cost={self.metrics.expected_bits}"]
        for c in self.categories:
            flag = "OK " if c.within_tolerance else "FAIL"
            lines.append(
                f"  [{flag}] cat={c.index} target={c.target} actual={c.actual} "
                f"|err|={c.absolute_error} <= eps={c.tolerance}"
            )
        for issue in self.issues:
            lines.append(f"  issue: {issue}")
        return "\n".join(lines)


def check_structure(tree: Tree, spec: Spec) -> tuple[list[str], bool, bool, bool, bool]:
    """返回 (issues, structural_ok, depth_ok, kraft_ok, no_unknown_labels)。"""
    issues: list[str] = []
    k = spec.num_categories
    max_depth = spec.max_depth
    unknown = 0
    leaf_count = 0

    def walk(node: Tree, depth: int) -> None:
        nonlocal unknown, leaf_count
        if isinstance(node, Leaf):
            leaf_count += 1
            if depth > max_depth:
                issues.append(f"叶子深度 {depth} 超过 max_depth={max_depth}")
            if node.kind == "category" and (node.index is None or not (0 <= node.index < k)):
                unknown += 1
                issues.append(f"出现未知类别标签 index={node.index!r}（类别数 {k}）")
            return
        if isinstance(node, Node):
            walk(node.left, depth + 1)
            walk(node.right, depth + 1)
            return
        issues.append(f"非法树节点类型 {type(node)!r}")

    walk(tree, 0)
    depth_ok = not any("超过 max_depth" in s for s in issues)
    no_unknown = unknown == 0

    metrics = compute_metrics(tree, k, max_depth)
    # 完整二叉前缀树的叶子概率和必须恰为 1（每个内部节点都有两个子节点）。
    kraft_ok = metrics.mass_sum == Fraction(1)
    if not kraft_ok:
        issues.append(f"叶子概率质量和为 {metrics.mass_sum}，不等于 1（树不完整/非前缀）")
    if metrics.N == 0:
        issues.append("所有叶子都是重试，接受概率为 0，永远无法产出类别")
    acceptance_positive = metrics.N > 0
    structural_ok = no_unknown and kraft_ok and acceptance_positive and not any(
        s.startswith("非法树节点") for s in issues
    )
    return issues, structural_ok, depth_ok, kraft_ok, no_unknown


def verify_tree(tree: Tree, spec: Spec) -> VerificationReport:
    """对任意树做完整验收（不依赖 :class:`Plan`）。"""
    issues, structural_ok, depth_ok, kraft_ok, no_unknown = check_structure(tree, spec)
    metrics = compute_metrics(tree, spec.num_categories, spec.max_depth)

    categories: list[CategoryReport] = []
    errors_ok = True
    for i in range(spec.num_categories):
        actual = metrics.probabilities[i] if metrics.N > 0 else Fraction(0)
        err = abs(actual - spec.targets[i])
        within = err <= spec.tolerances[i]
        if not within:
            errors_ok = False
            issues.append(
                f"类别 {i} 误差 {err} > 上限 {spec.tolerances[i]} "
                f"(target={spec.targets[i]}, actual={actual})"
            )
        categories.append(
            CategoryReport(
                index=i,
                target=spec.targets[i],
                tolerance=spec.tolerances[i],
                actual=actual,
                absolute_error=err,
                within_tolerance=within,
            )
        )

    accepted = structural_ok and errors_ok and depth_ok
    return VerificationReport(
        accepted=accepted,
        structural_ok=structural_ok,
        depth_ok=depth_ok,
        kraft_ok=kraft_ok,
        acceptance_positive=metrics.N > 0,
        no_unknown_labels=no_unknown,
        issues=issues,
        categories=categories,
        errors_satisfied=errors_ok,
        metrics=metrics,
    )


def run_simulation_checks(
    report: VerificationReport,
    spec: Spec,
    tree: Tree,
    *,
    samples: int = 100_000,
    seed: int = 20261208,
    sigma_margin: float = 6.0,
    cost_rel_margin: float = 0.08,
) -> SimulationResult:
    """运行合成仿真并做宽松但有统计依据的一致性检查（确定性种子）。"""
    sim = simulate_tree(tree, spec.num_categories, samples=samples, seed=seed)
    checks: dict[str, Any] = {}
    all_freq_ok = True
    for i, cat in enumerate(report.categories):
        emp = sim.empirical_probabilities[i]
        exact = cat.actual
        # 二项分布标准差 sqrt(p(1-p)/n)，用 sigma_margin 个标准差作边界
        import math

        sd = math.sqrt(float(exact * (1 - exact)) / samples) if 0 < exact < 1 else 0.0
        margin = sigma_margin * sd + 1.0 / samples
        ok = abs(float(emp - exact)) <= margin
        checks[f"category_{i}_freq_ok"] = ok
        checks[f"category_{i}_empirical"] = str(emp)
        checks[f"category_{i}_sigma"] = (
            abs(float(emp - exact)) / sd if sd > 0 else 0.0
        )
        all_freq_ok = all_freq_ok and ok
    cost_emp = sim.empirical_bits_float
    cost_exact = float(report.metrics.expected_bits)
    cost_ok = abs(cost_emp - cost_exact) <= max(cost_rel_margin * cost_exact, 0.25)
    checks["frequency_all_ok"] = all_freq_ok
    checks["cost_ok"] = cost_ok
    checks["cost_empirical_float"] = cost_emp
    checks["cost_exact_float"] = cost_exact
    report.simulation = sim
    report.simulation_checks = checks
    return sim


def accept_plan(
    plan: Plan,
    spec: Optional[Spec] = None,
    *,
    simulate: bool = False,
    samples: int = 100_000,
    seed: int = 20261208,
) -> VerificationReport:
    """验收一份 :class:`Plan`：结构 + 逐类误差 + 成本复算，可选合成仿真。"""
    sp = spec or plan.spec
    report = verify_tree(plan.tree, sp)

    cost_match = report.metrics.expected_bits == plan.cost
    report.cost_matches_plan = cost_match
    if not cost_match:
        report.issues.append(
            f"计划声明成本 {plan.cost} 与树重算成本 {report.metrics.expected_bits} 不一致"
        )
    if plan.optimal:
        # 最优性证书存在时，成本应与 DP 的 K/N 一致（verify_tree 已独立遍历）
        if report.metrics.K != plan.K or report.metrics.N != plan.N:
            report.issues.append(
                f"计划 K/N=({plan.K},{plan.N}) 与树度量 "
                f"({report.metrics.K},{report.metrics.N}) 不一致"
            )
            report.cost_matches_plan = False

    report.accepted = report.accepted and cost_match and (
        report.metrics.K == plan.K and report.metrics.N == plan.N
    )
    if simulate:
        run_simulation_checks(report, sp, plan.tree, samples=samples, seed=seed)
        if not report.simulation_checks.get("frequency_all_ok", False) or not report.simulation_checks.get("cost_ok", False):
            report.accepted = False
            report.issues.append("合成仿真一致性检查未通过（见 simulation_checks）")
    return report


def accept(tree_or_plan: Tree | Plan, spec: Optional[Spec] = None, **kwargs: Any) -> VerificationReport:
    """验收入口：可传树（需同时给 spec）或 :class:`Plan`。"""
    if isinstance(tree_or_plan, Plan):
        return accept_plan(tree_or_plan, spec, **kwargs)
    if spec is None:
        raise ValueError("验收裸树时必须提供 Spec")
    return verify_tree(tree_or_plan, spec)
