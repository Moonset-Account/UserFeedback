"""单步失败、回退范围与“回退可同拍完成”的交错验收。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from isolation_acceptance import parse_plan, verify_plan

from helpers import batch, constraint_ids, make_plan, scenario_statuses, step


class FailureRollbackTests(unittest.TestCase):
    def test_rollback_restores_connectivity_in_failure_path(self):
        # 冗余路径 A->B 直连 + A->X->B 绕行，allow A->B 恒成立。
        # s1 停用直连 A->B（绕行仍保连通）；s2 失败，回退范围含 s1：
        # 回退把 A->B 重新启用。失败场景必须全部满足，且代表路径含 FAIL 与 RB。
        data = make_plan(
            zones=["A", "B", "X"],
            edges=[("A", "B"), ("A", "X"), ("X", "B")],
            constraints=[("allow-a-b", "allow", "A", "B")],
            batches=[
                batch(
                    "b1",
                    [
                        step("s1", "disable", "A", "B"),
                        step("s2", "enable", "B", "X", rollback=["s1"]),
                    ],
                )
            ],
        )
        result = verify_plan(parse_plan(data))
        statuses = scenario_statuses(result)
        self.assertEqual(statuses["failure:s2"], "satisfied")
        self.assertEqual(statuses["failure:s1"], "satisfied")
        self.assertEqual(statuses["success"], "satisfied")
        self.assertEqual(result.status, "satisfied")
        failure_s2 = next(s for s in result.scenarios if s.scenario == "failure:s2")
        self.assertIn("FAIL:s2", failure_s2.representative_path)
        self.assertIn("RB:s1:s2", failure_s2.representative_path)

    def test_failure_interleaving_enumerated_with_redundant_path(self):
        # 与上例同构，额外断言失败场景穷举了 FAIL/在途 OK/RB 的多种交错状态。
        data = make_plan(
            zones=["A", "B", "X"],
            edges=[("A", "B"), ("A", "X"), ("X", "B")],
            constraints=[("allow-a-b", "allow", "A", "B")],
            batches=[
                batch(
                    "b1",
                    [
                        step("s1", "disable", "A", "B"),
                        step("s2", "enable", "B", "X", rollback=["s1"]),
                    ],
                )
            ],
        )
        result = verify_plan(parse_plan(data))
        self.assertEqual(result.status, "satisfied")
        self.assertTrue(result.exhausted)
        self.assertTrue(
            all(v == "satisfied" for v in scenario_statuses(result).values())
        )
        failure_s2 = next(s for s in result.scenarios if s.scenario == "failure:s2")
        # 同拍交错：FAIL 后 RB 与在途 OK 的全部线性化都被穷举。
        self.assertGreater(failure_s2.states_explored, 1)

    def test_missing_rollback_leaves_anomaly_in_failure_path(self):
        # 无冗余路径：s1 停用唯一边 A->B 后 allow A->B 即断。
        # 无论 s2 成功还是失败，最短异常都在 OK:s1 完成时触发（长度 2）。
        # 用批次门控区分场景：b2 的 s2 依赖 s1 回执，确保失败路径里 s1 必先完成。
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[("allow-a-b", "allow", "A", "B")],
            batches=[
                batch("b1", [step("s1", "disable", "A", "B")]),
                batch(
                    "b2",
                    [step("s2", "enable", "B", "A")],
                    requires=["s1"],
                ),
            ],
        )
        result = verify_plan(parse_plan(data))
        self.assertEqual(result.status, "anomaly")
        # 最短异常由 success 场景在 s1 完成时给出。
        self.assertEqual(result.anomaly.scenario, "success")
        self.assertEqual(result.anomaly.sequence, ("D:b1", "OK:s1"))
        self.assertEqual(constraint_ids(result), ["allow-a-b"])
        # 失败场景同样报异常（s1 已完成、边已断，且没有回退）。
        failure_s2 = next(s for s in result.scenarios if s.scenario == "failure:s2")
        self.assertEqual(failure_s2.status, "anomaly")
        self.assertIn("OK:s1", failure_s2.sequence)

    def test_same_beat_rollback_transient_violation_still_detected(self):
        # 初始 A<->B 双向连通，隔离 A->B 在初始即不成立——改为三区内设计：
        # 初始边 A->B、B->C（弱连通），隔离 C->A 成立（C 无出边）。
        # s1 启用 C->A（一旦完成即破坏隔离），s2 失败、回退 s1，同批派发。
        # 交错 OK:s1 -> FAIL:s2 -> RB:s1:s2 中，OK:s1 当拍即须被检出，
        # 证明“同拍也要逐事件校验”，不能只看回退后的终态。
        data = make_plan(
            zones=["A", "B", "C"],
            edges=[("A", "B"), ("B", "C")],
            constraints=[("iso-c-a", "forbid", "C", "A")],
            batches=[
                batch(
                    "b1",
                    [
                        step("s1", "enable", "C", "A"),
                        step("s2", "enable", "B", "A", rollback=["s1"]),
                    ],
                )
            ],
        )
        plan = parse_plan(data)
        result = verify_plan(plan)
        self.assertEqual(result.status, "anomaly")
        statuses = scenario_statuses(result)
        self.assertEqual(statuses["success"], "anomaly")
        self.assertEqual(statuses["failure:s2"], "anomaly")
        failure_anomaly = next(
            s for s in result.scenarios if s.scenario == "failure:s2"
        )
        # 最短异常序列恰好是 派发 -> s1 完成，回退尚未来得及同拍发生。
        self.assertEqual(failure_anomaly.sequence, ("D:b1", "OK:s1"))
        self.assertEqual([c.cid for c in failure_anomaly.violations], ["iso-c-a"])

    def test_failure_aborts_later_batches_but_inflight_steps_complete(self):
        # b1: s1 停用 A->B；b2（requires s1）: s2（失败步骤，启用 B->B 自环）
        # 与 s3（启用 B->A）同批；b3（requires s2）: s4 启用 B->A（不同边不会与 s3 冲突，
        # 故 b3 改用 A->A 自环）。隔离 B->A：s3 一旦完成即破坏隔离。
        # s2 失败不影响已在途的 s3；b3 因 s2 无成功回执而永不派发。
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[("iso-b-a", "forbid", "B", "A")],
            batches=[
                batch("b1", [step("s1", "disable", "A", "B")]),
                batch(
                    "b2",
                    [
                        step("s2", "enable", "B", "B", rollback=[]),
                        step("s3", "enable", "B", "A"),
                    ],
                    requires=["s1"],
                ),
                batch("b3", [step("s4", "enable", "A", "A")], requires=["s2"]),
            ],
        )
        result = verify_plan(parse_plan(data))
        failure_s2 = next(s for s in result.scenarios if s.scenario == "failure:s2")
        # b3 的派发事件在失败场景中根本不出现。
        self.assertNotIn("D:b3", failure_s2.representative_path)
        # 在途的 s3 仍可完成，并在完成时破坏隔离 -> 失败场景报异常。
        self.assertEqual(failure_s2.status, "anomaly")
        self.assertEqual(failure_s2.sequence, ("D:b1", "OK:s1", "D:b2", "OK:s3"))
        # 成功场景同样会因 s3/s4 建立 B->A 而报异常。
        success = next(s for s in result.scenarios if s.scenario == "success")
        self.assertEqual(success.status, "anomaly")
        self.assertIn("OK:s3", success.sequence)


if __name__ == "__main__":
    unittest.main()
