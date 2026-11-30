"""三种失败处置策略测试：ROW / STATEMENT / TRANSACTION。

包含顶层语句与嵌套子语句两个层面，验证回滚范围、记录状态与
派生写的撤销。
"""

import unittest

from trigger_engine import (
    AFTER,
    BEFORE,
    Engine,
    INSERT,
    Policy,
    RuleViolation,
    Schema,
    Script,
    TableSpec,
    Trigger,
    insert_row,
)
from trigger_engine.context import TriggerContext


def _schema() -> Schema:
    return Schema(
        [
            TableSpec("orders", ("id", "amount", "status")),
            TableSpec("ledger", ("id", "order_id", "entry")),
        ]
    )


def _initial():
    return {
        "orders": {
            "seed": {"id": "seed", "amount": 1, "status": "old"},
        }
    }


class RowPolicyTests(unittest.TestCase):
    def test_row_policy_discards_only_failing_row_and_its_derived(self
                                                                  ) -> None:
        def derive(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            ctx.exec(
                insert_row(
                    "ledger",
                    {"id": f"L-{ctx.new['id']}",
                     "order_id": ctx.new["id"], "entry": "x"},
                )
            )

        def reject_second(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            if ctx.new["id"] == "bad":
                raise RuleViolation("第二行故意失败", Policy.ROW)

        trigs = (
            Trigger(1, "orders", INSERT, BEFORE, reject_second),
            Trigger(2, "orders", INSERT, AFTER, derive),
        )
        script = Script(
            schema=_schema(),
            triggers=trigs,
            statements=(
                insert_row(
                    "orders",
                    {"id": "good", "amount": 10, "status": "new"},
                    {"id": "bad", "amount": 20, "status": "new"},
                    {"id": "also-good", "amount": 30, "status": "new"},
                ),
            ),
            initial_data=_initial(),
        )
        result = Engine().run(script)
        self.assertEqual(result.outcome, "committed")
        order_ids = [r["id"] for r in result.table_rows("orders")]
        self.assertEqual(order_ids, ["also-good", "good", "seed"])
        ledger_ids = [r["id"] for r in result.table_rows("ledger")]
        self.assertEqual(ledger_ids, ["L-also-good", "L-good"])
        # 失败行记录
        rows = [r for r in result.flat_records() if r.kind == "row"]
        failed = [r for r in rows if r.status == "failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0].detail["policy"], "ROW")

    def test_row_policy_rolls_back_derived_writes_of_failing_row(self
                                                                 ) -> None:
        def derive_then_fail(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            ctx.exec(
                insert_row(
                    "ledger",
                    {"id": "ghost", "order_id": ctx.new["id"],
                     "entry": "ghost"},
                )
            )
            raise RuleViolation("派生后失败", Policy.ROW)

        trig = Trigger(1, "orders", INSERT, AFTER, derive_then_fail)
        script = Script(
            schema=_schema(),
            triggers=(trig,),
            statements=(insert_row(
                "orders", {"id": "x", "amount": 1, "status": "n"}),),
        )
        result = Engine().run(script)
        self.assertEqual(result.table_rows("orders"), ())
        self.assertEqual(result.table_rows("ledger"), ())
        # 派生语句节点存在但被标记撤销
        undone = [r for r in result.flat_records()
                  if r.status == "undone" and r.kind == "statement"]
        self.assertTrue(undone)


class StatementPolicyTests(unittest.TestCase):
    def test_statement_policy_discards_whole_statement(self) -> None:
        def reject_middle(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            if ctx.new["id"] == "bad":
                raise RuleViolation("中间行失败", Policy.STATEMENT)

        trig = Trigger(1, "orders", INSERT, BEFORE, reject_middle)
        script = Script(
            schema=_schema(),
            triggers=(trig,),
            statements=(
                insert_row(
                    "orders",
                    {"id": "a", "amount": 1, "status": "n"},
                    {"id": "bad", "amount": 2, "status": "n"},
                    {"id": "c", "amount": 3, "status": "n"},
                ),
            ),
            initial_data=_initial(),
        )
        result = Engine().run(script)
        self.assertEqual(result.outcome, "committed")
        # 整句丢弃，只剩初始数据
        self.assertEqual(
            [r["id"] for r in result.table_rows("orders")], ["seed"]
        )
        stmt_rec = [r for r in result.records if r.kind == "statement"][0]
        self.assertEqual(stmt_rec.status, "rolled_back")
        self.assertEqual(stmt_rec.detail["applied_rows"], 0)

    def test_next_statement_still_runs_after_statement_rollback(self
                                                                 ) -> None:
        def fail_first(ctx: TriggerContext) -> None:
            if ctx.new is not None and ctx.new["id"] == "x":
                raise RuleViolation("首句失败", Policy.STATEMENT)

        trig = Trigger(1, "orders", INSERT, BEFORE, fail_first)
        script = Script(
            schema=_schema(),
            triggers=(trig,),
            statements=(
                insert_row("orders",
                           {"id": "x", "amount": 1, "status": "n"}),
                insert_row("orders",
                           {"id": "y", "amount": 2, "status": "n"}),
            ),
        )
        result = Engine().run(script)
        self.assertEqual(
            [r["id"] for r in result.table_rows("orders")], ["y"]
        )
        statuses = [r.status for r in result.records]
        self.assertEqual(statuses, ["rolled_back", "fired"])

    def test_nested_statement_failure_with_statement_policy(self) -> None:
        # 外层 AFTER 触发器发出嵌套语句；嵌套行失败且策略为 STATEMENT，
        # 嵌套语句整体丢弃，外层触发器继续（外层行不受影响）。
        def nested_caller(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            applied = ctx.exec(
                insert_row(
                    "ledger",
                    {"id": "ok1", "order_id": ctx.new["id"], "entry": "1"},
                    {"id": "boom", "order_id": "bad", "entry": "2"},
                )
            )
            # 嵌套语句整体回滚 => applied=0
            ctx.exec(
                insert_row(
                    "ledger",
                    {"id": "after", "order_id": ctx.new["id"],
                     "entry": "3"},
                )
            )
            self.assertEqual(applied, 0)

        def reject_boom(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            if ctx.new["id"] == "boom":
                raise RuleViolation("嵌套行失败", Policy.STATEMENT)

        trigs = (
            Trigger(1, "orders", INSERT, AFTER, nested_caller),
            Trigger(2, "ledger", INSERT, BEFORE, reject_boom),
        )
        script = Script(
            schema=_schema(),
            triggers=trigs,
            statements=(insert_row(
                "orders", {"id": "o1", "amount": 1, "status": "n"}),),
        )
        result = Engine().run(script)
        self.assertEqual(result.outcome, "committed")
        # 外层行保留；第一条嵌套语句整体丢弃，第二条嵌套语句成功
        self.assertEqual(
            [r["id"] for r in result.table_rows("ledger")], ["after"]
        )
        self.assertEqual(
            [r["id"] for r in result.table_rows("orders")], ["o1"]
        )


class TransactionPolicyTests(unittest.TestCase):
    def test_transaction_policy_rolls_back_everything_and_stops(self
                                                                 ) -> None:
        def fail_tx(ctx: TriggerContext) -> None:
            raise RuleViolation("致命错误", Policy.TRANSACTION)

        trig = Trigger(1, "orders", INSERT, BEFORE, fail_tx)
        script = Script(
            schema=_schema(),
            triggers=(trig,),
            statements=(
                insert_row("orders",
                           {"id": "a", "amount": 1, "status": "n"},
                           {"id": "b", "amount": 2, "status": "n"}),
                insert_row("orders",
                           {"id": "c", "amount": 3, "status": "n"}),
            ),
            initial_data=_initial(),
        )
        result = Engine().run(script)
        self.assertEqual(result.outcome, "aborted")
        self.assertIn("致命错误", result.abort_message or "")
        # 事务回滚到初始快照
        self.assertEqual(
            [r["id"] for r in result.table_rows("orders")], ["seed"]
        )
        # 第二条语句被跳过
        skipped = [r for r in result.records if r.status == "skipped"]
        self.assertEqual(len(skipped), 1)

    def test_nested_transaction_failure_aborts_outer(self) -> None:
        def call_nested(ctx: TriggerContext) -> None:
            ctx.exec(
                insert_row(
                    "ledger",
                    {"id": "L1", "order_id": "x", "entry": "1"},
                )
            )

        def ledger_fails(ctx: TriggerContext) -> None:
            raise RuleViolation("嵌套致命", Policy.TRANSACTION)

        trigs = (
            Trigger(1, "orders", INSERT, AFTER, call_nested),
            Trigger(2, "ledger", INSERT, AFTER, ledger_fails),
        )
        script = Script(
            schema=_schema(),
            triggers=trigs,
            statements=(
                insert_row("orders",
                           {"id": "o1", "amount": 1, "status": "n"}),
            ),
        )
        result = Engine().run(script)
        self.assertEqual(result.outcome, "aborted")
        self.assertEqual(result.table_rows("orders"), ())
        self.assertEqual(result.table_rows("ledger"), ())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
