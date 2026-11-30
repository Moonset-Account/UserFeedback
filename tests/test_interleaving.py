"""交错场景：同批并发步骤的某个合法完成顺序违反隔离/必要连通。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from isolation_acceptance import parse_plan, verify_plan

from helpers import batch, constraint_ids, make_plan, step


class InterleavingAnomalyTests(unittest.TestCase):
    def test_wrong_interleave_breaks_isolation(self):
        # 初始边 A->B、B->C（A 经 B 已可达 C，故隔离对不能选 A->C）。
        # 选隔离对 C->A：初始 C 只有出边到 B，B 无回到 A 的边，隔离成立。
        # 同批 s1 启用 C->A：s1 完成的瞬间 C 直达 A，隔离被破坏，
        # 最短异常序列 = 派发 -> s1 完成，与 s2 的相对顺序无关。
        data = make_plan(
            zones=["A", "B", "C"],
            edges=[("A", "B"), ("B", "C"), ("C", "B")],
            constraints=[
                ("iso-c-a", "forbid", "C", "A"),
            ],
            batches=[
                batch(
                    "b1",
                    [
                        step("s1", "enable", "C", "A"),
                        step("s2", "disable", "B", "C"),
                    ],
                )
            ],
        )
        result = verify_plan(parse_plan(data))
        self.assertEqual(result.status, "anomaly")
        self.assertIsNotNone(result.anomaly)
        # 最短异常序列：派发后 s1 完成即破坏隔离（两个事件）。
        self.assertEqual(result.anomaly.sequence, ("D:b1", "OK:s1"))
        self.assertEqual(constraint_ids(result), ["iso-c-a"])
        # 穷举在发现异常前一直进行，场景标记为 anomaly 而非 satisfied。
        self.assertEqual(result.anomaly.scenario, "success")

    def test_interleave_safe_when_receipt_gates_order(self):
        # 初始：A->B->C 唯一通路（allow A->C）。
        # b1: s1 先启用备用直连 A->C；
        # b2（requires s1）: s2 停用旧绕行边 B->C。
        # 门控保证备用直连建好后才拆旧路，任何中间状态 A 都可达 C。
        data = make_plan(
            zones=["A", "B", "C"],
            edges=[("A", "B"), ("B", "C")],
            constraints=[("allow-a-c", "allow", "A", "C")],
            batches=[
                batch("b1", [step("s1", "enable", "A", "C")]),
                batch(
                    "b2",
                    [step("s2", "disable", "B", "C")],
                    requires=["s1"],
                ),
            ],
        )
        result = verify_plan(parse_plan(data))
        self.assertEqual(result.status, "satisfied")
        self.assertTrue(result.exhausted)
        success = next(s for s in result.scenarios if s.scenario == "success")
        path = success.representative_path
        # 回执门控：s1 完成早于 b2 派发与 s2 完成。
        self.assertLess(path.index("OK:s1"), path.index("D:b2"))
        self.assertLess(path.index("D:b2"), path.index("OK:s2"))

    def test_allow_violation_picked_up_in_interleave(self):
        # 唯一路径 A->B->C；同批停用两条边，先停 B->C 的顺序立刻断开 A 到 C。
        # 另加一个与 A/B/C 弱连通但不参与路径的区 D，避免任何单边操作外的歧义。
        data = make_plan(
            zones=["A", "B", "C"],
            edges=[("A", "B"), ("B", "C")],
            constraints=[("allow-a-c", "allow", "A", "C")],
            batches=[
                batch(
                    "b1",
                    [
                        step("s1", "disable", "A", "B"),
                        step("s2", "disable", "B", "C"),
                    ],
                )
            ],
        )
        result = verify_plan(parse_plan(data))
        self.assertEqual(result.status, "anomaly")
        # 字典序 OK:s1 < OK:s2；s1 完成（断 A->B）同样使 A 不可达 C，
        # 两个顺序都是长度 2 的异常，BFS 同层字典序最小者为 OK:s1。
        self.assertEqual(result.anomaly.sequence, ("D:b1", "OK:s1"))
        self.assertEqual(constraint_ids(result), ["allow-a-c"])


if __name__ == "__main__":
    unittest.main()
