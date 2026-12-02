"""规划器测试：正常场景、题面边界、无解判定、加权最优与多组交错。

最优性的关键证据来自与测试内独立暴力枚举（按总代价剪枝）的对拍，而不仅是
求解器自证。
"""

import os
import sys
import time
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
for path in (ROOT, TESTS_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

import eink_clear as ec  # noqa: E402
import synthetic as S  # noqa: E402
from helpers import brute_min_safe_cost  # noqa: E402


class TestNormalAndBoundary(unittest.TestCase):
    def test_already_safe_equivalent_whites_returns_empty_zero_cost(self) -> None:
        problem = S.equivalent_whites_problem()
        result = ec.find_clearance(problem)
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.actions, ())
        self.assertEqual(result.cost, 0)
        report = ec.evaluate_sequence(problem, ())
        self.assertTrue(report.safe)
        # 两个互换白状态在公开键下观察等价，诊断应为不可区分。
        self.assertIsNone(ec.diagnose(problem, ()))

    def test_single_state_panel_needs_no_erase(self) -> None:
        group = ec.GroupSpec(
            name="单态组",
            states=("W",),
            colors={"W": "white"},
            erase={"清": {"W": "W"}},
            page={"翻": {"W": "W"}},
            white_color="white",
        )
        problem = ec.PanelProblem(
            groups=(group,),
            initial_states=(("W",),),
            commands=(ec.EraseCommand("清", 1),),
            page_keys=("翻",),
        )
        result = ec.find_clearance(problem)
        self.assertTrue(result.ok)
        self.assertEqual((result.actions, result.cost), ((), 0))

    def test_no_solution_is_decided_by_exhaustion(self) -> None:
        problem = S.impossible_identity_problem()
        result = ec.find_clearance(problem)
        self.assertFalse(result.ok)
        self.assertIsNone(result.cost)
        self.assertEqual(result.actions, ())
        # 唯一指令是恒等映射：可达节点只有起点一个，搜索完整穷尽。
        self.assertEqual(result.reachable_nodes, 1)
        self.assertEqual(result.explored_nodes, 1)
        # 暴力枚举 cost<=6（noop cost2，即长度 0..3）也没有任何安全词。
        best, words = brute_min_safe_cost(problem, cap=6)
        self.assertIsNone(best)
        self.assertEqual(words, [])
        # 但诊断能力不受影响：恒等擦屏后甲/乙式两白仍可被一次翻页区分。
        distinction = ec.diagnose(problem, ("noop",))
        self.assertIsNotNone(distinction)
        self.assertEqual(distinction.keys, ("p",))

    def test_empty_initial_list_is_rejected(self) -> None:
        group = S.impossible_identity_problem().groups[0]
        with self.assertRaises(ec.SpecError):
            ec.PanelProblem(
                groups=(group,),
                initial_states=(),
                commands=(ec.EraseCommand("noop", 2),),
                page_keys=("p",),
            )


class TestWeightedOptimality(unittest.TestCase):
    def test_cheap_composition_beats_expensive_one_shot(self) -> None:
        problem = S.weighted_merge_problem()
        result = ec.find_clearance(problem)
        self.assertTrue(result.ok, result.reason)
        # 夹具设计中唯一 cost=2 的安全词是 u->v；cost5 的 deep 更慢。
        self.assertEqual(result.cost, 2)
        self.assertEqual(result.actions, ("u", "v"))

        report = ec.evaluate_sequence(problem, result.actions)
        self.assertTrue(report.safe, report.reasons)
        self.assertEqual(report.final_states, (("A",), ("A",)))

        # 独立暴力：代价上界 2 内最优代价也是 2，且最优词恰好只有 uv。
        best, words = brute_min_safe_cost(problem, cap=2)
        self.assertEqual(best, 2)
        self.assertEqual(words, [("u", "v")])

        # 代价上界放到 5（含 deep），最优仍为 2，排除“求解器漏看廉价组合”。
        best5, words5 = brute_min_safe_cost(problem, cap=5)
        self.assertEqual(best5, 2)
        self.assertIn(("u", "v"), words5)

        # 求解出的计划在交接后不可区分。
        self.assertIsNone(ec.diagnose(problem, result.actions))


class TestMultiGroupInterleaving(unittest.TestCase):
    def setUp(self) -> None:
        self.problem = S.interleaved_two_group_problem()

    def test_shared_sequence_interleaves_opposite_chains(self) -> None:
        result = ec.find_clearance(self.problem)
        self.assertTrue(result.ok, result.reason)
        # 两条组内链各需 2 个不同指令且顺序相反；联合交错词最优耗时 3。
        self.assertEqual(result.cost, 3)
        self.assertEqual(result.actions, ("x", "y", "x"))

        report = ec.evaluate_sequence(self.problem, result.actions)
        self.assertTrue(report.safe, report.reasons)
        self.assertTrue(all(report.white_ok))
        self.assertTrue(all(report.equivalent_ok))
        # 两组终态都收敛到各自规范白状态。
        self.assertEqual(report.final_states, (("A0", "B0"), ("A0", "B0")))

        # 独立暴力对拍：cost<=3 的最优词有两个交错解 xyx / yxy。
        best, words = brute_min_safe_cost(self.problem, cap=3)
        self.assertEqual(best, 3)
        self.assertEqual(set(words), {("x", "y", "x"), ("y", "x", "y")})
        self.assertIn(result.actions, words)

        # 反例：单组视角的两个两指令词都不能同时满足两组。
        self.assertFalse(ec.is_safe_sequence(self.problem, ("x", "y")))
        self.assertFalse(ec.is_safe_sequence(self.problem, ("y", "x")))
        # 手工交错词 yxy 同样安全（平局的另一个最优解）。
        self.assertTrue(ec.is_safe_sequence(self.problem, ("y", "x", "y")))

        # 最优计划后任何初态对都不可区分。
        self.assertIsNone(ec.diagnose(self.problem, result.actions))

    def test_three_groups_max_domain_scale_terminates_and_verifies(self) -> None:
        # 显式构造题面上限规模：3 组 × 每组 6 状态 × 4 条指令 × 2 个公开键。
        import random

        rng = random.Random(20261203)
        groups = []
        for gi in range(3):
            states = tuple(f"g{gi}s{i}" for i in range(6))
            colors = {s: rng.choice(("white", "black")) for s in states}
            colors[states[0]] = "white"

            def table() -> dict[str, str]:
                return {s: rng.choice(states) for s in states}

            erase = {
                "c1": table(),
                "c2": table(),
                "c3": table(),
                "reset": {s: states[0] for s in states},
            }
            page = {"p": table(), "q": table()}
            groups.append(
                ec.GroupSpec(
                    name=f"电极组{gi + 1}",
                    states=states,
                    colors=colors,
                    erase=erase,
                    page=page,
                    white_color="white",
                )
            )
        initial_states = (
            (groups[0].states[0], groups[1].states[0], groups[2].states[0]),
            (groups[0].states[1], groups[1].states[2], groups[2].states[3]),
            (groups[0].states[4], groups[1].states[5], groups[2].states[1]),
        )
        problem = ec.PanelProblem(
            groups=tuple(groups),
            initial_states=initial_states,
            commands=(
                ec.EraseCommand("c1", 1),
                ec.EraseCommand("c2", 1),
                ec.EraseCommand("c3", 1),
                ec.EraseCommand("reset", 4),
            ),
            page_keys=("p", "q"),
        )

        started = time.perf_counter()
        result = ec.find_clearance(problem)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 30.0, "上限规模搜索应在 30 秒内完成")
        self.assertTrue(result.ok, result.reason)
        self.assertLessEqual(result.cost, 4)
        report = ec.evaluate_sequence(problem, result.actions)
        self.assertTrue(report.safe, report.reasons)
        self.assertIsNone(ec.diagnose(problem, result.actions))

        best, _words = brute_min_safe_cost(problem, cap=4)
        self.assertEqual(result.cost, best)


class TestSpecValidation(unittest.TestCase):
    def test_missing_transition_table_raises(self) -> None:
        group = ec.GroupSpec(
            name="坏组",
            states=("A", "B"),
            colors={"A": "white", "B": "white"},
            erase={"only_one": {"A": "A", "B": "B"}},
            page={},
        )
        with self.assertRaises(ec.SpecError):
            ec.PanelProblem(
                groups=(group,),
                initial_states=(("A",),),
                commands=(ec.EraseCommand("only_one", 1), ec.EraseCommand("other", 1)),
                page_keys=(),
            )

    def test_unknown_action_raises_in_evaluate_and_diagnose(self) -> None:
        problem = S.impossible_identity_problem()
        with self.assertRaises(ec.SpecError):
            ec.evaluate_sequence(problem, ("not_a_command",))
        with self.assertRaises(ec.SpecError):
            ec.diagnose(problem, ("not_a_command",))

    def test_non_positive_cost_rejected(self) -> None:
        with self.assertRaises(ec.SpecError):
            ec.EraseCommand("bad", 0)
        with self.assertRaises(ec.SpecError):
            ec.EraseCommand("bad", -2)

    def test_parse_action_sequence_forms(self) -> None:
        problem = S.weighted_merge_problem()
        self.assertEqual(
            ec.parse_action_sequence(["u", "v"], problem), ("u", "v")
        )
        self.assertEqual(
            ec.parse_action_sequence("u, v", problem), ("u", "v")
        )
        self.assertEqual(
            ec.parse_action_sequence("u→v", problem), ("u", "v")
        )
        # 无分隔符的拼接按最长指令名匹配。
        self.assertEqual(
            ec.parse_action_sequence("uv", problem), ("u", "v")
        )
        with self.assertRaises(ec.SpecError):
            ec.parse_action_sequence("u xyz", problem)


if __name__ == "__main__":
    unittest.main(verbosity=2)
