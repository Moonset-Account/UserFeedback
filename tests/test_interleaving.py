"""交错动作序列、历史枚举计数与移纸边界的综合测试。"""

import unittest

from _helpers import (
    DOTS_A,
    DOTS_B,
    Backspace,
    Correct,
    PaperObservation,
    RibbonObservation,
    CorrectionObservation,
    Strike,
    build_problem,
)
from typewriter_forensics import CONTRADICTION, replay, solve


class TestInterleaving(unittest.TestCase):
    def test_full_interleaved_workflow(self):
        # 列0打A -> 列1打B -> 退格回列1 -> 纠错B -> 退格回列0 -> 列0覆打B
        # -> 退格 -> 纠错B（提走列0最新B，A重现）
        actions = [
            Strike("A"),        # 列0，车到1
            Strike("B"),        # 列1，车到2
            Backspace(),        # 车到1
            Correct("B"),       # 提走列1的B
            Backspace(),        # 车到0
            Strike("B"),        # 列0覆打B，车到1
            Backspace(),        # 车到0
            Correct("B"),       # 提走列0上层B，A重现
        ]
        problem = build_problem(
            [[a] for a in actions],
            move_range=(0, 3),
            ribbon_observation=RibbonObservation(("A", "B", "B")),
            ribbon_offset_range=(0, 0),
            correction_observation=CorrectionObservation(("B", "B")),
            correction_offset_range=(0, 0),
            paper_observations=[
                PaperObservation(0, DOTS_A),
                PaperObservation(1, frozenset()),
            ],
            queries=[(0, "A"), (0, "B"), (1, "B")],
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.compatible_histories), 1)
        self.assertEqual(result.verdict_of(0, "A"), "necessary")
        self.assertEqual(result.verdict_of(0, "B"), "necessary")
        self.assertEqual(result.verdict_of(1, "B"), "necessary")

        run = result.witnesses[0].replay
        # 列1 被清空，列0 只剩 A
        self.assertEqual(run.visible_at(problem, 1), frozenset())
        self.assertEqual(run.visible_at(problem, 0), DOTS_A)
        # 色带三次击打印迹完整保留
        self.assertEqual(
            run.final_state.ribbon, {0: "A", 1: "B", 2: "B"}
        )
        # 纠错带两次有效提起
        self.assertEqual(
            run.final_state.correction_tape, {0: "B", 1: "B"}
        )

    def test_history_enumeration_count(self):
        # 两步各 2 个击打候选 -> 4 条历史；越界分支被剪枝
        problem = build_problem(
            [[Strike("A"), Strike("B")], [Strike("A"), Strike("C")]],
            move_range=(0, 3),
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.compatible_histories), 4)

    def test_branch_pruned_when_carriage_hits_boundary(self):
        # 移纸范围只允许两列；两步击打后第二步右移越界，仅退格分支可行
        problem = build_problem(
            [[Strike("A")], [Strike("B"), Backspace()]],
            move_range=(0, 1),
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.compatible_histories), 1)
        actions = result.compatible_histories[0]
        self.assertIsInstance(actions[1], Backspace)

    def test_backspace_correct_restrike_interleaving(self):
        # 经典打字机纠错：打A、退格、纠错A、重打B
        actions = [
            Strike("A"),
            Backspace(),
            Correct("A"),
            Strike("B"),
        ]
        problem = build_problem(
            [[a] for a in actions],
            move_range=(0, 2),
            ribbon_observation=RibbonObservation(("A", "B")),
            ribbon_offset_range=(0, 0),
            correction_observation=CorrectionObservation(("A",)),
            correction_offset_range=(0, 0),
            paper_observations=[PaperObservation(0, DOTS_B)],
            queries=[(0, "A"), (0, "B")],
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        # A 虽被提走，但确实曾经打过
        self.assertEqual(result.verdict_of(0, "A"), "necessary")
        self.assertEqual(result.verdict_of(0, "B"), "necessary")

    def test_replay_traces_carriage_and_tape_indices(self):
        actions = [
            Strike("A"),
            Backspace(),
            Correct("A"),
        ]
        problem = build_problem([[a] for a in actions], move_range=(0, 1))
        run = replay(problem, actions)
        self.assertIsNone(run.error)
        traces = run.traces
        self.assertEqual(
            (traces[0].carriage_before, traces[0].carriage_after), (0, 1)
        )
        self.assertEqual(traces[0].ribbon_index, 0)
        self.assertEqual(traces[1].carriage_after, 0)
        self.assertEqual(traces[2].correction_index, 0)
        self.assertTrue(traces[2].effective_correction)
        self.assertEqual(traces[2].lifted_glyph, "A")


if __name__ == "__main__":
    unittest.main()
