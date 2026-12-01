"""测试共享辅助：构造问题并对每条见证轨迹做独立复核。"""

from __future__ import annotations

import unittest

from lightseq import (
    Problem,
    Relation,
    RowState,
    solve,
    verify_trajectory,
)

L = RowState.LIT
D = RowState.DARK
X = RowState.OCCLUDED


class SolverCase(unittest.TestCase):
    def assert_witnesses_verify(self, problem: Problem, result) -> None:
        self.assertTrue(result.feasible, msg=result.describe())
        for relation, trajectory in result.witnesses.items():
            errors = verify_trajectory(problem, trajectory)
            self.assertEqual(
                errors,
                [],
                msg=f"轨迹复核失败({relation.value}): {errors}\n"
                f"{trajectory.render_text()}",
            )
            self.assertIs(trajectory.relation, relation)

    def assert_relations(self, result, expected: set[Relation]) -> None:
        self.assertEqual(set(result.relations), expected)

    def assert_infeasible_core_minimal(self, problem: Problem, result) -> None:
        """不可行诊断给出的矛盾核必须真正最小：去掉核内任一观察即变可行。"""
        self.assertFalse(result.feasible)
        self.assertIsNotNone(result.contradiction)
        core = result.contradiction.conflicting_observations
        self.assertTrue(core, msg="矛盾核不应为空（视界类矛盾另有专门测试）")
        keep_full = {(s, f, r) for s, f, r, _ in core}
        from lightseq.solver import (  # 延迟导入，仅测试使用内部函数
            _feasible,
            _subproblem_with_observations,
        )
        for s, f, r, _ in core:
            reduced = keep_full - {(s, f, r)}
            self.assertTrue(
                _feasible(_subproblem_with_observations(problem, reduced)),
                msg=f"矛盾核非最小：删除 片段{s}帧{f}行{r} 后仍不可行",
            )
        # 核本身（作为观察集合）不可行
        self.assertFalse(
            _feasible(_subproblem_with_observations(problem, keep_full))
        )
