"""正常场景：所有合法并发顺序与单步失败路径均满足约束。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from isolation_acceptance import parse_plan, verify_plan

from helpers import batch, constraint_ids, make_plan, scenario_statuses, step


class SatisfiedPlanTests(unittest.TestCase):
    def test_safe_two_step_plan_all_scenarios_satisfied(self):
        # 初始 A->B；s1 停用 A->B，s2 启用 B->A，同批任意交错。
        # 约束：allow A->B（仅在 s1 停用且 s2 未补偿前有风险，但 B->A 不补偿 A->B）。
        # 为保证全交错安全，增加冗余边 A->X->B 维持必要连通；
        # 隔离 B->A 仅在 s2 完成后才需要考察——s2 完成建立 B->A，故不能 forbid B->A。
        # 这里改用 forbid C->A：图中不存在任何通往 C 的入边，C 永远不可达 A，恒定安全，
        # 重点验证穷举引擎在多交错/多失败场景下完整枚举且无误报。
        data = make_plan(
            zones=["A", "B", "X"],
            edges=[("A", "B"), ("A", "X"), ("X", "B")],
            constraints=[
                ("allow-a-b", "allow", "A", "B"),
                ("iso-x-a", "forbid", "X", "A"),
            ],
            batches=[
                batch(
                    "b1",
                    [
                        step("s1", "disable", "A", "B"),
                        step("s2", "enable", "B", "X"),
                    ],
                )
            ],
        )
        plan = parse_plan(data)
        result = verify_plan(plan)

        self.assertEqual(result.status, "satisfied")
        self.assertTrue(result.exhausted)
        self.assertIsNone(result.anomaly)
        self.assertEqual(plan.step_count, 2)
        # success + failure:s1 + failure:s2 共 3 个场景。
        self.assertEqual(
            scenario_statuses(result),
            {"success": "satisfied", "failure:s1": "satisfied", "failure:s2": "satisfied"},
        )
        # 同批两个步骤存在两种完成顺序，BFS 应实际枚举到多个状态。
        success = next(s for s in result.scenarios if s.scenario == "success")
        self.assertGreater(success.states_explored, 1)
        self.assertEqual(constraint_ids(result), [])
        # 成功代表路径包含派发与两个完成事件。
        self.assertEqual(
            set(success.representative_path), {"D:b1", "OK:s1", "OK:s2"}
        )

    def test_gated_plan_receipts_order_dispatch(self):
        # s2 批次依赖 s1 的回执：s1 未成功前 b2 不可派发，顺序被严格约束。
        data = make_plan(
            zones=["A", "B", "C"],
            edges=[("A", "B"), ("B", "C")],
            constraints=[
                ("allow-a-c", "allow", "A", "C"),
                ("iso-c-a", "forbid", "C", "A"),
            ],
            batches=[
                batch("b1", [step("s1", "enable", "A", "C")]),
                batch("b2", [step("s2", "disable", "B", "C")], requires=["s1"]),
            ],
        )
        result = verify_plan(parse_plan(data))
        self.assertEqual(result.status, "satisfied")
        self.assertTrue(result.exhausted)
        statuses = scenario_statuses(result)
        self.assertTrue(all(v == "satisfied" for v in statuses.values()))

        success = next(s for s in result.scenarios if s.scenario == "success")
        path = success.representative_path
        # 派发顺序与完成顺序都遵守回执偏序。
        self.assertLess(path.index("D:b1"), path.index("D:b2"))
        self.assertLess(path.index("OK:s1"), path.index("D:b2"))
        self.assertLess(path.index("D:b2"), path.index("OK:s2"))


if __name__ == "__main__":
    unittest.main()
