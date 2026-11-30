"""题面规定的两个回放场景 + 可重放确定性测试。

* 场景一：多行语句第二行 ROW 失败；
* 场景二：触发器嵌套语句失败，分别以 ROW / STATEMENT 回放；
* 每个场景连续执行两次，断言最终表与执行记录签名逐字节一致。
"""

import unittest

from trigger_engine import Engine, Policy
from trigger_engine.records import (
    FAILED,
    UNDONE,
)
from trigger_engine.scenarios import (
    build_depth_scenario,
    build_nested_failure_scenario,
    build_row_failure_scenario,
)


class RowFailureScenarioTests(unittest.TestCase):
    def setUp(self) -> None:
        self.result = Engine().run(build_row_failure_scenario())

    def test_failing_row_and_its_derived_write_are_discarded(self) -> None:
        self.assertEqual(self.result.outcome, "committed")
        # 物料表只剩 A、C，B 被丢弃
        self.assertEqual(
            sorted(self.result.final_tables["items"].keys()),
            ["A", "C"],
        )
        # B 的派生审计 log-B 从未落库
        self.assertEqual(
            sorted(self.result.final_tables["item_log"].keys()),
            ["log-A", "log-C"],
        )

    def test_discarded_write_invisible_in_later_trigger_view(self) -> None:
        probes = self.result.final_tables["read_probe"]
        # C 行探针只能看到 log-A、log-C，绝不能看到 log-B
        self.assertEqual(probes["probe-C"]["visible_logs"],
                         "log-A,log-C")
        self.assertEqual(probes["probe-A"]["visible_logs"], "log-A")

    def test_execution_record_parent_child_relationship(self) -> None:
        flat = self.result.flat_records()
        # node_id 按执行顺序连续分配
        self.assertEqual([r.node_id for r in flat],
                         list(range(len(flat))))
        # 顶层语句的 parent 为空；其余节点都能找到父节点
        ids = {r.node_id for r in flat}
        for rec in flat:
            if rec.parent_id is None:
                self.assertEqual(rec.kind, "statement")
            else:
                self.assertIn(rec.parent_id, ids)
        # 失败行记录带 ROW 策略
        failed_rows = [r for r in flat
                       if r.kind == "row" and r.status == FAILED]
        self.assertEqual(len(failed_rows), 1)
        self.assertEqual(failed_rows[0].detail["key"], "B")
        self.assertEqual(failed_rows[0].detail["policy"],
                         Policy.ROW.name)

    def test_replay_is_byte_identical(self) -> None:
        again = Engine().run(build_row_failure_scenario())
        self.assertEqual(
            self.result.replay_signature(),
            again.replay_signature(),
        )
        self.assertEqual(self.result.to_dict(), again.to_dict())


class NestedFailureScenarioTests(unittest.TestCase):
    def test_row_policy_keeps_first_transfer(self) -> None:
        result = Engine().run(
            build_nested_failure_scenario(Policy.ROW)
        )
        self.assertEqual(result.outcome, "committed")
        accounts = result.final_tables["accounts"]
        # 第一笔 50 元转账成功：cash 100->50，bonus 50->100
        self.assertEqual(accounts["cash"]["balance"], 50)
        self.assertEqual(accounts["bonus"]["balance"], 100)
        # 第二笔被 ROW 丢弃，transfers 只留 tx1，审计只留 audit-tx1
        self.assertEqual(
            sorted(result.final_tables["transfers"].keys()), ["tx1"]
        )
        self.assertEqual(
            sorted(result.final_tables["audit_log"].keys()),
            ["audit-tx1"],
        )
        # 嵌套语句挂在触发器记录下（父子关系）
        nested = [
            r for r in result.flat_records()
            if r.kind == "statement" and r.parent_id is not None
        ]
        self.assertTrue(nested)
        for rec in nested:
            parent = next(
                x for x in result.flat_records()
                if x.node_id == rec.parent_id
            )
            self.assertEqual(parent.kind, "trigger")

    def test_statement_policy_discards_whole_outer_statement(self) -> None:
        result = Engine().run(
            build_nested_failure_scenario(Policy.STATEMENT)
        )
        self.assertEqual(result.outcome, "committed")
        accounts = result.final_tables["accounts"]
        # 整句回滚：余额恢复初始值
        self.assertEqual(accounts["cash"]["balance"], 100)
        self.assertEqual(accounts["bonus"]["balance"], 50)
        self.assertEqual(result.final_tables["transfers"], {})
        self.assertEqual(result.final_tables["audit_log"], {})
        # 顶层语句状态 rolled_back；第一条语句的行（含其嵌套子语句里
        # 的行）全部被标 undone，失败行本身保持 failed
        top = result.records[0]
        self.assertEqual(top.status, "rolled_back")
        undone_rows = [
            r for r in result.flat_records()
            if r.kind == "row" and r.status == UNDONE
        ]
        failed_rows = [
            r for r in result.flat_records()
            if r.kind == "row" and r.status == FAILED
        ]
        self.assertGreaterEqual(len(undone_rows), 1)
        self.assertEqual(len(failed_rows), 1)

    def test_transaction_policy_aborts_and_restores_snapshot(self) -> None:
        result = Engine().run(
            build_nested_failure_scenario(Policy.TRANSACTION)
        )
        self.assertEqual(result.outcome, "aborted")
        accounts = result.final_tables["accounts"]
        self.assertEqual(accounts["cash"]["balance"], 100)
        self.assertEqual(accounts["bonus"]["balance"], 50)

    def test_both_policies_replay_identically(self) -> None:
        for policy in (Policy.ROW, Policy.STATEMENT, Policy.TRANSACTION):
            first = Engine().run(build_nested_failure_scenario(policy))
            second = Engine().run(build_nested_failure_scenario(policy))
            self.assertEqual(
                first.replay_signature(),
                second.replay_signature(),
                f"{policy.name} 策略重放结果不一致",
            )


class DepthScenarioReplayTests(unittest.TestCase):
    def test_depth_scenario_replay(self) -> None:
        builder = lambda: build_depth_scenario(2)
        first = Engine(max_trigger_depth=2).run(builder())
        second = Engine(max_trigger_depth=2).run(builder())
        self.assertEqual(
            first.replay_signature(), second.replay_signature()
        )
        self.assertEqual(first.outcome, "aborted")

    def test_fired_records_have_stable_ids_across_replay(self) -> None:
        result = Engine().run(build_row_failure_scenario())
        again = Engine().run(build_row_failure_scenario())
        first_ids = [
            (r.node_id, r.kind, r.name, r.status)
            for r in result.flat_records()
        ]
        second_ids = [
            (r.node_id, r.kind, r.name, r.status)
            for r in again.flat_records()
        ]
        self.assertEqual(first_ids, second_ids)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
