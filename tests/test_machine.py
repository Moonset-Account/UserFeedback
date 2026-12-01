"""机器层机械语义测试：退格、击打推进、纠错提起与旧笔画重现。"""

import unittest

from _helpers import (
    DOTS_A,
    DOTS_B,
    DOTS_C,
    Backspace,
    Correct,
    Strike,
    build_problem,
)
from typewriter_forensics import (
    ERR_BAD_ACTION,
    ERR_OUT_OF_RANGE,
    Layer,
    advance,
    ever_struck,
    initial_state,
    replay,
    visible_dots,
)


class TestMachineBasics(unittest.TestCase):
    def test_strike_writes_layer_advances_ribbon_and_moves_carriage(self):
        problem = build_problem([[Strike("A")]])
        state = initial_state(problem)
        new_state, error = advance(problem, state, 0, Strike("A"))
        self.assertIsNone(error)
        # 色带推进并留印迹
        self.assertEqual(new_state.strike_count, 1)
        self.assertEqual(new_state.ribbon, {0: "A"})
        # 字车自动右移
        self.assertEqual(new_state.carriage, 1)
        # 纸格 0 出现存活层
        self.assertEqual(new_state.paper[0], (Layer(serial=0, glyph="A", alive=True),))
        self.assertEqual(visible_dots(new_state, problem, 0), DOTS_A)

    def test_backspace_only_moves_carriage(self):
        problem = build_problem([[Strike("A")], [Backspace()]])
        run = replay(problem, [Strike("A"), Backspace()])
        self.assertIsNone(run.error)
        state = run.final_state
        self.assertEqual(state.carriage, 0)
        # 两带计数与纸带均不因退格改变
        self.assertEqual(state.strike_count, 1)
        self.assertEqual(state.correction_count, 0)
        self.assertEqual(state.correction_tape, {})
        self.assertEqual(visible_dots(state, problem, 0), DOTS_A)

    def test_correction_lifts_latest_matching_and_restores_underlying(self):
        # A 打在 0；退格；B 覆打 0；退格；纠错 B -> 仅 B 被提起，A 重现
        actions = [
            Strike("A"),
            Backspace(),
            Strike("B"),
            Backspace(),
            Correct("B"),
        ]
        problem = build_problem([[a] for a in actions])
        run = replay(problem, actions)
        self.assertIsNone(run.error)
        state = run.final_state
        layers = state.paper[0]
        self.assertTrue(layers[0].alive)  # A 仍在
        self.assertFalse(layers[1].alive)  # B 已提起
        self.assertEqual(visible_dots(state, problem, 0), DOTS_A)
        # 纠错带记录被提走的 B
        self.assertEqual(state.correction_tape, {0: "B"})
        self.assertEqual(state.correction_count, 1)
        # 曾经打过 B 依然成立
        self.assertTrue(ever_struck(state, 0, "B"))

    def test_correction_never_erases_ribbon_evidence(self):
        actions = [
            Strike("A"),
            Backspace(),
            Strike("B"),
            Backspace(),
            Correct("B"),
        ]
        problem = build_problem([[a] for a in actions])
        run = replay(problem, actions)
        self.assertEqual(run.final_state.ribbon, {0: "A", 1: "B"})

    def test_correction_targets_latest_alive_same_glyph_only(self):
        # A, B(覆打), B(再覆打)；纠错 B 应只提走最新一层 B，旧 B 仍在
        actions = [
            Strike("A"),
            Backspace(),
            Strike("B"),
            Backspace(),
            Strike("B"),
            Backspace(),
            Correct("B"),
        ]
        problem = build_problem([[a] for a in actions])
        run = replay(problem, actions)
        layers = run.final_state.paper[0]
        self.assertEqual(
            [layer.alive for layer in layers], [True, True, False]
        )

    def test_correction_ignores_different_glyph(self):
        # 格上只有 A，纠错 B 找不到同字模 -> 无效纠错
        actions = [Strike("A"), Backspace(), Correct("B")]
        problem = build_problem([[a] for a in actions])
        run = replay(problem, actions)
        state = run.final_state
        self.assertEqual(state.correction_count, 1)  # 带仍推进
        self.assertEqual(state.correction_tape, {})  # 无印迹
        self.assertTrue(state.paper[0][0].alive)
        self.assertEqual(visible_dots(state, problem, 0), DOTS_A)
        self.assertFalse(run.traces[-1].effective_correction)

    def test_ineffective_then_effective_correction_share_tape_indices(self):
        # 先无效纠错（占用纠错带 0 格），再有效纠错（落在 1 格）
        actions = [
            Strike("A"),
            Backspace(),
            Correct("B"),  # 无效，带推进到 1
            Correct("A"),  # 有效，写入带格 1
        ]
        problem = build_problem([[a] for a in actions])
        run = replay(problem, actions)
        self.assertEqual(run.final_state.correction_tape, {1: "A"})
        self.assertEqual(run.final_state.correction_count, 2)

    def test_dead_layer_not_recorrected(self):
        # B 被提起后再次纠错 B：不会重复提起，只再推进一格带
        actions = [
            Strike("A"),
            Backspace(),
            Strike("B"),
            Backspace(),
            Correct("B"),
            Correct("B"),
        ]
        problem = build_problem([[a] for a in actions])
        run = replay(problem, actions)
        state = run.final_state
        self.assertEqual(state.correction_tape, {0: "B"})
        self.assertEqual(state.correction_count, 2)
        self.assertFalse(state.paper[0][1].alive)

    def test_overstrike_union_dots(self):
        actions = [Strike("A"), Backspace(), Strike("B")]
        problem = build_problem([[a] for a in actions])
        run = replay(problem, actions)
        self.assertEqual(
            visible_dots(run.final_state, problem, 0), DOTS_A | DOTS_B
        )

    def test_carriage_boundary_backspace_below_min(self):
        problem = build_problem([[Backspace()]], move_range=(0, 2), start_column=0)
        state = initial_state(problem)
        new_state, error = advance(problem, state, 0, Backspace())
        self.assertIsNone(new_state)
        self.assertEqual(error, ERR_OUT_OF_RANGE)

    def test_carriage_boundary_strike_advances_past_max(self):
        # 字车在最大列击打，自动右移会越界 -> 不相容
        problem = build_problem([[Strike("C")]], move_range=(0, 0), start_column=0)
        state = initial_state(problem)
        new_state, error = advance(problem, state, 0, Strike("C"))
        self.assertIsNone(new_state)
        self.assertEqual(error, ERR_OUT_OF_RANGE)

    def test_correct_at_boundary_keeps_carriage(self):
        problem = build_problem(
            [[Strike("A")], [Backspace()], [Correct("A")]],
            move_range=(0, 1),
        )
        run = replay(problem, [Strike("A"), Backspace(), Correct("A")])
        self.assertIsNone(run.error)
        self.assertEqual(run.final_state.carriage, 0)

    def test_action_not_in_candidates_rejected(self):
        problem = build_problem([[Strike("A")]])
        state = initial_state(problem)
        new_state, error = advance(problem, state, 0, Strike("B"))
        self.assertIsNone(new_state)
        self.assertEqual(error, ERR_BAD_ACTION)

    def test_independent_columns_do_not_interfere(self):
        # A 在列 0，前进到列 1 打 C；两格互不影响
        actions = [Strike("A"), Strike("C")]
        problem = build_problem([[a] for a in actions])
        run = replay(problem, actions)
        state = run.final_state
        self.assertEqual(visible_dots(state, problem, 0), DOTS_A)
        self.assertEqual(visible_dots(state, problem, 1), DOTS_C)
        self.assertEqual(state.carriage, 2)


if __name__ == "__main__":
    unittest.main()
