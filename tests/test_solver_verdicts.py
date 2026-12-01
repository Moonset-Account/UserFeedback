"""询问三态（必然/可能/不可能）与纸面观察剪枝测试。"""

import unittest

from _helpers import (
    DOTS_A,
    DOTS_B,
    DOTS_C,
    Backspace,
    Correct,
    PaperObservation,
    RibbonObservation,
    Strike,
    build_problem,
)
from typewriter_forensics import (
    IMPOSSIBLE,
    NECESSARY,
    POSSIBLE,
    solve,
)


class TestVerdicts(unittest.TestCase):
    def test_necessary_when_all_histories_struck(self):
        # 唯一动作就是打 A
        problem = build_problem(
            [[Strike("A")]], queries=[(0, "A")]
        )
        result = solve(problem)
        self.assertEqual(result.verdict_of(0, "A"), NECESSARY)
        self.assertIsNotNone(result.queries[0].yes_witness)
        self.assertIsNone(result.queries[0].no_witness)

    def test_impossible_when_no_history_struck(self):
        problem = build_problem(
            [[Strike("A")]], queries=[(0, "B")]
        )
        result = solve(problem)
        self.assertEqual(result.verdict_of(0, "B"), IMPOSSIBLE)
        self.assertIsNone(result.queries[0].yes_witness)
        self.assertIsNotNone(result.queries[0].no_witness)

    def test_possible_when_histories_diverge(self):
        # 第 0 步可打 A 或 B，两种历史都相容
        problem = build_problem(
            [[Strike("A"), Strike("B")]], queries=[(0, "A")]
        )
        result = solve(problem)
        self.assertEqual(result.verdict_of(0, "A"), POSSIBLE)
        self.assertEqual(len(result.compatible_histories), 2)
        q = result.queries[0]
        self.assertIsNotNone(q.yes_witness)
        self.assertIsNotNone(q.no_witness)

    def test_ever_struck_remains_necessary_after_correction_lifts_it(self):
        # B 被纠错提起，但“曾经打过 B”仍为必然
        actions = [
            Strike("A"),
            Backspace(),
            Strike("B"),
            Backspace(),
            Correct("B"),
        ]
        problem = build_problem(
            [[a] for a in actions],
            paper_observations=[PaperObservation(0, DOTS_A)],
            queries=[(0, "B"), (0, "A")],
        )
        result = solve(problem)
        self.assertEqual(result.verdict_of(0, "B"), NECESSARY)
        self.assertEqual(result.verdict_of(0, "A"), NECESSARY)

    def test_paper_observation_extra_dot_contradicts(self):
        # 只打 A，却要求可见点阵多出 B 独有 (2,0)
        problem = build_problem(
            [[Strike("A")]],
            paper_observations=[PaperObservation(0, DOTS_A | frozenset({(2, 0)}))],
        )
        result = solve(problem)
        self.assertEqual(result.status, "contradiction")

    def test_paper_observation_missing_dot_contradicts(self):
        # 打了 A+B，观察只报 A 的点 -> 多出的点不允许
        actions = [Strike("A"), Backspace(), Strike("B")]
        problem = build_problem(
            [[a] for a in actions],
            paper_observations=[PaperObservation(0, DOTS_A)],
        )
        result = solve(problem)
        self.assertEqual(result.status, "contradiction")

    def test_paper_observation_pins_history_among_branches(self):
        # 分支 A 或 B；点阵不同，观察 A 的点可锁定 A 分支
        problem = build_problem(
            [[Strike("A"), Strike("B")]],
            paper_observations=[PaperObservation(0, DOTS_A)],
            queries=[(0, "A"), (0, "B")],
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.compatible_histories), 1)
        self.assertEqual(result.verdict_of(0, "A"), NECESSARY)
        self.assertEqual(result.verdict_of(0, "B"), IMPOSSIBLE)

    def test_identical_bitmap_distinct_glyph_yields_possible(self):
        # A 与 D 点阵完全相同，纸面无法区分字模标识 -> 可能
        problem = build_problem(
            [[Strike("A"), Strike("D")]],
            paper_observations=[PaperObservation(0, DOTS_A)],
            queries=[(0, "A"), (0, "D")],
        )
        result = solve(problem)
        self.assertEqual(result.verdict_of(0, "A"), POSSIBLE)
        self.assertEqual(result.verdict_of(0, "D"), POSSIBLE)
        self.assertEqual(len(result.compatible_histories), 2)

    def test_unobserved_column_is_unconstrained(self):
        # 观察列 0，列 1 不观察；列 1 打什么都不影响相容性
        problem = build_problem(
            [[Strike("A")], [Strike("B"), Strike("C")]],
            paper_observations=[PaperObservation(0, DOTS_A)],
            queries=[(1, "B"), (1, "C")],
        )
        result = solve(problem)
        self.assertEqual(len(result.compatible_histories), 2)
        self.assertEqual(result.verdict_of(1, "B"), POSSIBLE)
        self.assertEqual(result.verdict_of(1, "C"), POSSIBLE)

    def test_ribbon_plus_paper_together_disambiguate(self):
        # 纸面无法区分 A/D，但色带印迹保留字模标识 -> 锁定为 A
        problem = build_problem(
            [[Strike("A"), Strike("D")]],
            ribbon_observation=RibbonObservation(("A",)),
            ribbon_offset_range=(0, 0),
            paper_observations=[PaperObservation(0, DOTS_A)],
            queries=[(0, "A"), (0, "D")],
        )
        result = solve(problem)
        self.assertEqual(result.verdict_of(0, "A"), NECESSARY)
        self.assertEqual(result.verdict_of(0, "D"), IMPOSSIBLE)
        self.assertEqual(len(result.compatible_histories), 1)


if __name__ == "__main__":
    unittest.main()
