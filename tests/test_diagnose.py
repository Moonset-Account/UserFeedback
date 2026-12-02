"""诊断功能测试：最短公开按键序列、边界与初态对映射。"""

import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
for path in (ROOT, TESTS_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

import eink_clear as ec  # noqa: E402
import synthetic as S  # noqa: E402
from eink_clear.scenarios import acceptance_problem  # noqa: E402
from helpers import key_words_by_length, oracle_shortest_distinction  # noqa: E402


def simulate_color_vector_trace(problem, initial, actions, keys):
    """独立模拟：返回整屏颜色向量沿 ``keys`` 的轨迹（含交接当下）。"""
    current = list(initial)
    for action in actions:
        for gi, group in enumerate(problem.groups):
            current[gi] = group.erase[action][current[gi]]

    def vector():
        return tuple(
            problem.groups[gi].colors[current[gi]]
            for gi in range(len(problem.groups))
        )

    trace = [vector()]
    for key in keys:
        for gi, group in enumerate(problem.groups):
            current[gi] = group.page[key][current[gi]]
        trace.append(vector())
    return trace


def word_distinguishes_any_pair(problem, actions, keys) -> bool:
    traces = [
        simulate_color_vector_trace(problem, initial, actions, keys)
        for initial in problem.initial_states
    ]
    for i in range(len(traces)):
        for j in range(i + 1, len(traces)):
            if any(color_a != color_b for color_a, color_b in zip(traces[i], traces[j])):
                return True
    return False


class TestDiagnosisBoundaries(unittest.TestCase):
    def test_two_presses_needed_before_color_differs(self) -> None:
        problem = S.two_press_distinction_problem()
        distinction = ec.diagnose(problem, ())
        self.assertIsNotNone(distinction)
        assert distinction is not None

        self.assertEqual(distinction.initial_a, ("X",))
        self.assertEqual(distinction.initial_b, ("Y",))
        self.assertEqual(distinction.keys, ("p", "p"))
        self.assertEqual(distinction.key_count, 2)
        # 交接当下与第一次按键后都同色，第二次按键后分叉。
        self.assertEqual(distinction.trace_a, ("white", "white", "black"))
        self.assertEqual(distinction.trace_b, ("white", "white", "white"))
        self.assertEqual(distinction.first_diff_step(), 2)

        # 独立枚举：长度 0、1 的所有键词都不能区分任何初态对。
        for length in range(0, 2):
            for word in key_words_by_length(problem.page_keys, length):
                self.assertFalse(
                    word_distinguishes_any_pair(problem, (), word), word
                )
        # 独立整屏向量 BFS 预言机同样给出最短长度 2。
        self.assertEqual(oracle_shortest_distinction(problem, ()), 2)

    def test_already_different_at_handover_returns_empty_keys(self) -> None:
        problem = S.already_different_problem()
        distinction = ec.diagnose(problem, ())
        self.assertIsNotNone(distinction)
        assert distinction is not None
        self.assertEqual(
            {distinction.initial_a, distinction.initial_b},
            {("W",), ("K",)},
        )
        self.assertEqual(distinction.keys, ())
        self.assertEqual(distinction.key_count, 0)
        self.assertEqual(distinction.first_diff_step(), 0)
        self.assertEqual(distinction.trace_a, ("white",))
        self.assertEqual(distinction.trace_b, ("black",))
        self.assertEqual(oracle_shortest_distinction(problem, ()), 0)

    def test_diagnose_length_matches_independent_oracle(self) -> None:
        problem = S.interleaved_two_group_problem()
        adopted_words = (
            (),
            ("x",),
            ("y",),
            ("x", "y"),
            ("y", "x"),
            ("x", "y", "x"),
        )
        for adopted in adopted_words:
            with self.subTest(adopted=adopted):
                distinction = ec.diagnose(problem, adopted)
                oracle_length = oracle_shortest_distinction(problem, adopted)
                if oracle_length is None:
                    self.assertIsNone(distinction)
                    continue
                self.assertIsNotNone(distinction)
                assert distinction is not None
                self.assertEqual(distinction.key_count, oracle_length)

                # 返回的键词经独立模拟确实让返回的两种整屏初态出现颜色差异。
                trace_a = simulate_color_vector_trace(
                    problem, distinction.initial_a, adopted, distinction.keys
                )
                trace_b = simulate_color_vector_trace(
                    problem, distinction.initial_b, adopted, distinction.keys
                )
                self.assertNotEqual(trace_a[-1], trace_b[-1])

                # 所有短于返回长度的键词都不能区分任何初态对（全局最短性）。
                for length in range(0, distinction.key_count):
                    for keys in key_words_by_length(problem.page_keys, length):
                        self.assertFalse(
                            word_distinguishes_any_pair(problem, adopted, keys),
                            msg=f"存在更短区分词 {keys}（adopted={adopted}）",
                        )

    def test_returned_initial_states_are_listed_full_states(self) -> None:
        problem = S.interleaved_two_group_problem()
        distinction = ec.diagnose(problem, ("x",))
        self.assertIsNotNone(distinction)
        assert distinction is not None
        self.assertIn(distinction.initial_a, problem.initial_states)
        self.assertIn(distinction.initial_b, problem.initial_states)
        self.assertNotEqual(distinction.initial_a, distinction.initial_b)
        self.assertIn(distinction.group_index, range(len(problem.groups)))


class TestDistinguishSpecificPair(unittest.TestCase):
    def test_acceptance_specific_pair(self) -> None:
        problem = acceptance_problem()
        # initial_states[0]=甲白, [1]=乙白
        distinction = ec.distinguish_initial_pair(problem, ("快擦",), 0, 1)
        self.assertIsNotNone(distinction)
        assert distinction is not None
        self.assertEqual(distinction.initial_a, ("甲白",))
        self.assertEqual(distinction.initial_b, ("乙白",))
        self.assertEqual(distinction.keys, ("翻页",))

    def test_same_index_returns_none_and_bad_index_raises(self) -> None:
        problem = acceptance_problem()
        self.assertIsNone(
            ec.distinguish_initial_pair(problem, ("快擦",), 0, 0)
        )
        with self.assertRaises(IndexError):
            ec.distinguish_initial_pair(problem, ("快擦",), 0, 9)
        with self.assertRaises(IndexError):
            ec.distinguish_initial_pair(problem, ("快擦",), -1, 1)

    def test_deep_brush_pair_not_distinguishable(self) -> None:
        problem = acceptance_problem()
        self.assertIsNone(
            ec.distinguish_initial_pair(problem, ("深刷",), 0, 1)
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
