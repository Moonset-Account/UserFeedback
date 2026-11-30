"""读取视图隔离与递归深度界限测试。

题面硬性要求：一次被丢弃的派生修改不能出现在后续触发器的读取视图里。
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
from trigger_engine.errors import TriggerDepthExceeded


def _schema() -> Schema:
    return Schema(
        [
            TableSpec("items", ("id", "qty")),
            TableSpec("derived", ("id", "source")),
            TableSpec("probes", ("id", "seen")),
        ]
    )


class ReadViewIsolationTests(unittest.TestCase):
    def test_discarded_derived_write_invisible_to_later_triggers(self
                                                                  ) -> None:
        def derive(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            ctx.exec(
                insert_row(
                    "derived",
                    {"id": f"D-{ctx.new['id']}", "source": ctx.new["id"]},
                )
            )

        def fail_bad_row(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            if ctx.new["id"] == "bad":
                raise RuleViolation("坏行", Policy.ROW)

        observations: dict[str, list[str]] = {}

        def probe(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            seen = sorted(ctx.table_rows("derived").keys())
            observations[ctx.new["id"]] = seen
            ctx.exec(
                insert_row(
                    "probes",
                    {"id": f"P-{ctx.new['id']}", "seen": ",".join(seen)},
                )
            )

        trigs = (
            Trigger(1, "items", INSERT, BEFORE, fail_bad_row),
            Trigger(2, "items", INSERT, AFTER, derive),
            Trigger(3, "items", INSERT, AFTER, probe),
        )
        script = Script(
            schema=_schema(),
            triggers=trigs,
            statements=(
                insert_row(
                    "items",
                    {"id": "a", "qty": 1},
                    {"id": "bad", "qty": 2},
                    {"id": "c", "qty": 3},
                ),
            ),
        )
        result = Engine().run(script)
        # 坏行的派生写 D-bad 从未落库
        self.assertEqual(
            sorted(result.final_tables["derived"].keys()),
            ["D-a", "D-c"],
        )
        # 关键断言：后续行 c 的探针视图里没有 D-bad
        self.assertEqual(observations["a"], ["D-a"])
        self.assertEqual(observations["c"], ["D-a", "D-c"])
        # 探针表也只有成功行的记录
        self.assertEqual(
            sorted(result.final_tables["probes"].keys()),
            ["P-a", "P-c"],
        )

    def test_statement_rollback_hides_all_derived_writes(self) -> None:
        seen_after_rollback: list[str] = []

        def derive(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            ctx.exec(
                insert_row(
                    "derived",
                    {"id": f"D-{ctx.new['id']}", "source": ctx.new["id"]},
                )
            )

        def fail_third(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            if ctx.new["id"] == "c":
                raise RuleViolation("第三行失败", Policy.STATEMENT)

        def probe(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            if ctx.new["id"] == "d":
                seen_after_rollback.extend(
                    sorted(ctx.table_rows("derived").keys())
                )

        # 探针序号在派生触发器之前：探针只应看到此前语句留下的视图
        trigs = (
            Trigger(1, "items", INSERT, BEFORE, fail_third),
            Trigger(2, "items", INSERT, AFTER, probe),
            Trigger(3, "items", INSERT, AFTER, derive),
        )
        script = Script(
            schema=_schema(),
            triggers=trigs,
            statements=(
                insert_row(
                    "items",
                    {"id": "a", "qty": 1},
                    {"id": "b", "qty": 2},
                    {"id": "c", "qty": 3},
                ),
                insert_row("items", {"id": "d", "qty": 4}),
            ),
        )
        result = Engine().run(script)
        # 第一条语句整体回滚后，第二条语句 d 的探针看不到 D-a/D-b/D-c；
        # 探针在 d 自己的派生写之前执行，因此视图里同样没有 D-d
        self.assertEqual(seen_after_rollback, [])
        # 最终表只保留第二条语句成功行的派生写
        self.assertEqual(
            sorted(result.final_tables["derived"].keys()), ["D-d"]
        )

    def test_read_view_is_a_copy(self) -> None:
        captured: dict = {}

        def tamper(ctx: TriggerContext) -> None:
            view = ctx.table_rows("items")
            # 试图篡改视图不应影响工作存储
            list(view.values())[0]["qty"] = 999
            captured["ok"] = True

        trig = Trigger(1, "items", INSERT, AFTER, tamper)
        script = Script(
            schema=Schema([TableSpec("items", ("id", "qty"))]),
            triggers=(trig,),
            statements=(insert_row("items", {"id": "x", "qty": 1}),),
        )
        result = Engine().run(script)
        self.assertEqual(captured.get("ok"), True)
        self.assertEqual(
            result.final_tables["items"]["x"]["qty"], 1
        )


class DepthLimitTests(unittest.TestCase):
    def _recursive_script(self) -> Script:
        def recurse(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            level = ctx.new["qty"]
            ctx.exec(
                insert_row(
                    "items",
                    {"id": f"n{level + 1}", "qty": level + 1},
                )
            )

        trig = Trigger(1, "items", INSERT, AFTER, recurse)
        return Script(
            schema=Schema([TableSpec("items", ("id", "qty"))]),
            triggers=(trig,),
            statements=(insert_row("items", {"id": "n0", "qty": 0}),),
        )

    def test_depth_zero_forbids_nested_statements(self) -> None:
        result = Engine(
            max_trigger_depth=0, depth_policy=Policy.ROW
        ).run(self._recursive_script())
        # 深度 0 + ROW 策略：顶层行的 AFTER 触发器发子语句即失败，
        # 该行连同派生写被丢弃，事务整体仍提交
        self.assertEqual(result.outcome, "committed")
        self.assertEqual(result.final_tables["items"], {})
        depth_rec = [
            r for r in result.flat_records()
            if r.message and "深度" in r.message
        ]
        self.assertTrue(depth_rec)
        row_rec = [r for r in result.flat_records() if r.kind == "row"][0]
        self.assertEqual(row_rec.status, "failed")
        self.assertEqual(row_rec.detail["policy"], Policy.ROW.name)

    def test_depth_breach_inside_nested_row_keeps_outer_row(self) -> None:
        # max_depth=1：顶层行的子语句（depth 1）成功；孙语句（depth 2）
        # 越界。越界发生在嵌套行 n1 上，按 ROW 只丢 n1，顶层 n0 保留。
        result = Engine(
            max_trigger_depth=1, depth_policy=Policy.ROW
        ).run(self._recursive_script())
        self.assertEqual(result.outcome, "committed")
        self.assertEqual(
            sorted(result.final_tables["items"].keys()), ["n0"]
        )

    def test_depth_limit_transaction_policy_aborts_all(self) -> None:
        result = Engine(
            max_trigger_depth=2,
            depth_policy=Policy.TRANSACTION,
        ).run(self._recursive_script())
        self.assertEqual(result.outcome, "aborted")
        self.assertEqual(result.final_tables["items"], {})
        self.assertIsInstance(result.abort_message, str)
        self.assertIn("深度", result.abort_message)

    def test_depth_limit_row_policy_keeps_outer_rows(self) -> None:
        result = Engine(
            max_trigger_depth=2, depth_policy=Policy.ROW
        ).run(self._recursive_script())
        self.assertEqual(result.outcome, "committed")
        # n0、n1 已成功，n2 行因深度越界被丢弃
        self.assertEqual(
            sorted(result.final_tables["items"].keys()), ["n0", "n1"]
        )

    def test_depth_violation_is_rule_violation_subtype(self) -> None:
        self.assertTrue(issubclass(TriggerDepthExceeded, RuleViolation))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
