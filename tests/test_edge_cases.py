"""题面强调的额外边界：纠错目标选择、偏移多解、零步与容量上限。"""

import unittest

from _helpers import (
    DOTS_A,
    DOTS_B,
    Backspace,
    Correct,
    CorrectionObservation,
    PaperObservation,
    RibbonObservation,
    Strike,
    build_problem,
)
from typewriter_forensics import (
    IMPOSSIBLE,
    NECESSARY,
    POSSIBLE,
    replay,
    solve,
)


class TestCorrectionEdgeCases(unittest.TestCase):
    def test_repeated_corrections_lift_one_layer_each(self):
        # 同格 A, B, B：连续两次纠错 B，依次提走两个 B 层，A 始终保留
        actions = [
            Strike("A"),
            Backspace(),
            Strike("B"),
            Backspace(),
            Strike("B"),
            Backspace(),
            Correct("B"),
            Correct("B"),
        ]
        problem = build_problem([[a] for a in actions], move_range=(0, 2))
        run = replay(problem, actions)
        layers = run.final_state.paper[0]
        self.assertEqual(
            [layer.alive for layer in layers], [True, False, False]
        )
        # 两次有效纠错依次落在纠错带 0、1 格
        self.assertEqual(
            run.final_state.correction_tape, {0: "B", 1: "B"}
        )
        self.assertEqual(run.visible_at(problem, 0), DOTS_A)

    def test_correction_skips_dead_older_same_glyph(self):
        # 打 B、纠错 B（提起）；再打 B、再纠错 B：第二次只提新层
        actions = [
            Strike("B"),
            Backspace(),
            Correct("B"),
            Strike("B"),
            Backspace(),
            Correct("B"),
        ]
        problem = build_problem([[a] for a in actions], move_range=(0, 2))
        run = replay(problem, actions)
        layers = run.final_state.paper[0]
        self.assertEqual(
            [layer.alive for layer in layers], [False, False]
        )
        self.assertEqual(
            run.final_state.correction_tape, {0: "B", 1: "B"}
        )
        # 两次纠错连续有效，之后没有第三次纠错，带格 2 不存在
        self.assertNotIn(2, run.final_state.correction_tape)

    def test_ineffective_correction_shifts_observation_alignment(self):
        # 无效纠错占带格 0；观察 A 必须用偏移 1 才能命中有效纠错
        actions = [
            Strike("A"),
            Backspace(),
            Correct("B"),  # 无效
            Correct("A"),  # 有效，带格 1
        ]
        problem = build_problem(
            [[a] for a in actions],
            correction_observation=CorrectionObservation(("A",)),
            correction_offset_range=(0, 1),
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        self.assertEqual(
            {w.correction_offset for w in result.witnesses}, {1}
        )

    def test_multiple_feasible_offsets_keep_all_histories(self):
        # 色带全是同一个字模 A 时，多个偏移都吻合，历史仍相容
        actions = [Strike("A"), Strike("A"), Strike("A")]
        problem = build_problem(
            [[a] for a in actions],
            ribbon_observation=RibbonObservation(("A",)),
            ribbon_offset_range=(0, 2),
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        # 唯一动作历史；求解器选其中一个可行偏移作为代表证据
        self.assertEqual(len(result.compatible_histories), 1)
        self.assertIn(result.witnesses[0].ribbon_offset, (0, 1, 2))

    def test_zero_steps_blank_paper(self):
        problem = build_problem(
            [],
            paper_observations=[PaperObservation(0, frozenset())],
            queries=[(0, "A")],
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.compatible_histories), 1)
        self.assertEqual(result.verdict_of(0, "A"), IMPOSSIBLE)

    def test_verdict_robust_under_history_cap(self):
        # 4 步二元分支共 16 条历史，把上限压到 3：结论仍必须正确
        problem = build_problem(
            [[Strike("A"), Strike("B")] for _ in range(4)],
            move_range=(0, 6),
            queries=[(0, "A")],
        )
        result = solve(problem, max_histories=3)
        self.assertEqual(result.status, "ok")
        # 列 0 只被第 0 步影响，A/B 两种情况都存在 -> 可能
        self.assertEqual(result.verdict_of(0, "A"), POSSIBLE)
        self.assertLessEqual(len(result.compatible_histories), 3)

    def test_backspace_only_chain_at_boundary(self):
        # 从列 2 连续退格到列 0，全程不碰带与纸
        actions = [Backspace(), Backspace()]
        problem = build_problem(
            [[a] for a in actions],
            move_range=(0, 3),
            start_column=2,
            paper_observations=[PaperObservation(0, frozenset())],
            queries=[(0, "A")],
        )
        result = solve(problem)
        self.assertEqual(result.status, "ok")
        state = result.witnesses[0].replay.final_state
        self.assertEqual(state.carriage, 0)
        self.assertEqual(state.strike_count, 0)
        self.assertEqual(state.correction_count, 0)
        self.assertEqual(result.verdict_of(0, "A"), IMPOSSIBLE)

    def test_necessary_and_possible_coexist_across_queries(self):
        # 第 0 步必打 A（列0）；第 2 步在列1可选 B/C
        problem = build_problem(
            [
                [Strike("A")],
                [Strike("B")],
                [Strike("B"), Strike("C")],
            ],
            move_range=(0, 4),
            queries=[(0, "A"), (2, "B"), (2, "C"), (1, "A")],
        )
        result = solve(problem)
        self.assertEqual(result.verdict_of(0, "A"), NECESSARY)
        self.assertEqual(result.verdict_of(2, "B"), POSSIBLE)
        self.assertEqual(result.verdict_of(2, "C"), POSSIBLE)
        self.assertEqual(result.verdict_of(1, "A"), IMPOSSIBLE)


if __name__ == "__main__":
    unittest.main()
