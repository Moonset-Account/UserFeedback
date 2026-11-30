"""基础 CRUD 与触发器机制测试。

覆盖：增删改正常路径、BEFORE/AFTER 时机、声明序号顺序、when 条件跳过、
BEFORE 触发器改写 NEW、UPDATE 的 changes 语义、DELETE 语义。
"""

import unittest

from trigger_engine import (
    AFTER,
    BEFORE,
    Engine,
    INSERT,
    Policy,
    Schema,
    Script,
    TableSpec,
    Trigger,
    UPDATE,
    delete_row,
    insert_row,
    update_row,
)
from trigger_engine.context import TriggerContext


def _schema() -> Schema:
    return Schema(
        [
            TableSpec("widgets", ("id", "name", "qty")),
            TableSpec("events", ("id", "ref", "text")),
        ]
    )


class BasicCrudTests(unittest.TestCase):
    def test_insert_update_delete_happy_path(self) -> None:
        script = Script(
            schema=_schema(),
            triggers=(),
            statements=(
                insert_row("widgets", {"id": 1, "name": "a", "qty": 3},
                           {"id": 2, "name": "b", "qty": 4}),
                update_row("widgets", {"id": 1, "qty": 9}),
                delete_row("widgets", {"id": 2}),
            ),
        )
        result = Engine().run(script)
        self.assertEqual(result.outcome, "committed")
        rows = result.table_rows("widgets")
        self.assertEqual(rows, ({"id": 1, "name": "a", "qty": 9},))

    def test_update_keeps_untouched_columns(self) -> None:
        script = Script(
            schema=_schema(),
            triggers=(),
            statements=(
                insert_row("widgets", {"id": 7, "name": "keep", "qty": 1}),
                update_row("widgets", {"id": 7, "qty": 2}),
            ),
        )
        result = Engine().run(script)
        (row,) = result.table_rows("widgets")
        self.assertEqual(row["name"], "keep")
        self.assertEqual(row["qty"], 2)

    def test_multi_row_statement_applies_in_declared_order(self) -> None:
        seen: list[int] = []

        def observe(ctx: TriggerContext) -> None:
            assert ctx.new is not None
            seen.append(ctx.new["id"])

        trig = Trigger(1, "widgets", INSERT, BEFORE, observe)
        script = Script(
            schema=_schema(),
            triggers=(trig,),
            statements=(
                insert_row("widgets",
                           {"id": 3, "name": "c", "qty": 1},
                           {"id": 1, "name": "a", "qty": 1},
                           {"id": 2, "name": "b", "qty": 1}),
            ),
        )
        Engine().run(script)
        self.assertEqual(seen, [3, 1, 2])


class TriggerTimingTests(unittest.TestCase):
    def test_before_can_mutate_new_and_after_sees_applied_row(self) -> None:
        def default_qty(ctx: TriggerContext) -> None:
            if ctx.new is not None and "qty" not in ctx.new:
                ctx.new["qty"] = 0

        def after_check(ctx: TriggerContext) -> None:
            row = ctx.get_row("widgets", ctx.new["id"])  # type: ignore[index]
            self.assertIsNotNone(row)  # AFTER 时行已在工作存储
            ctx.exec(
                insert_row("events",
                           {"id": f"e-{ctx.new['id']}",  # type: ignore[index]
                            "ref": ctx.new["id"],  # type: ignore[index]
                            "text": "seen"})
            )

        trigs = (
            Trigger(1, "widgets", INSERT, BEFORE, default_qty),
            Trigger(2, "widgets", INSERT, AFTER, after_check),
        )
        script = Script(
            schema=_schema(),
            triggers=trigs,
            statements=(insert_row("widgets",
                                   {"id": 1, "name": "x"}),),
        )
        result = Engine().run(script)
        self.assertEqual(result.table_rows("widgets")[0]["qty"], 0)
        self.assertEqual(len(result.table_rows("events")), 1)

    def test_ordinal_determines_fire_order(self) -> None:
        order: list[str] = []

        def make(tag: str):
            def fn(ctx: TriggerContext) -> None:
                order.append(tag)
            return fn

        # 故意乱序声明，引擎必须按 ordinal 排
        trigs = (
            Trigger(30, "widgets", INSERT, BEFORE, make("third")),
            Trigger(10, "widgets", INSERT, BEFORE, make("first")),
            Trigger(20, "widgets", INSERT, BEFORE, make("second")),
        )
        script = Script(
            schema=_schema(),
            triggers=trigs,
            statements=(insert_row("widgets",
                                   {"id": 1, "name": "x", "qty": 1}),),
        )
        Engine().run(script)
        self.assertEqual(order, ["first", "second", "third"])

    def test_duplicate_ordinal_rejected(self) -> None:
        def noop(ctx: TriggerContext) -> None:
            return None

        trigs = (
            Trigger(1, "widgets", INSERT, BEFORE, noop),
            Trigger(1, "events", INSERT, BEFORE, noop),
        )
        with self.assertRaises(ValueError):
            Script(schema=_schema(), triggers=trigs, statements=())

    def test_when_predicate_skips_trigger_and_records_skipped(self) -> None:
        def should_not_run(ctx: TriggerContext) -> None:
            raise AssertionError("when=False 时触发器不应执行")

        trig = Trigger(
            1, "widgets", INSERT, BEFORE, should_not_run,
            when=lambda ctx: ctx.new is not None and ctx.new["id"] == 999,
        )
        script = Script(
            schema=_schema(),
            triggers=(trig,),
            statements=(insert_row("widgets",
                                   {"id": 1, "name": "x", "qty": 1}),),
        )
        result = Engine().run(script)
        flat = result.flat_records()
        skipped = [r for r in flat if r.status == "skipped"]
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0].name, trig.name)


class IntegrityTests(unittest.TestCase):
    def test_duplicate_key_row_rejected_by_default_row_policy(self) -> None:
        script = Script(
            schema=_schema(),
            triggers=(),
            statements=(
                insert_row("widgets", {"id": 1, "name": "a", "qty": 1}),
                insert_row("widgets", {"id": 1, "name": "dup", "qty": 2},
                           {"id": 2, "name": "ok", "qty": 2}),
            ),
        )
        result = Engine().run(script)
        ids = [r["id"] for r in result.table_rows("widgets")]
        self.assertEqual(ids, [1, 2])  # 冲突行丢弃，后续行继续

    def test_update_missing_row_rejected(self) -> None:
        script = Script(
            schema=_schema(),
            triggers=(),
            statements=(update_row("widgets", {"id": 404, "qty": 1}),),
        )
        result = Engine().run(script)
        self.assertEqual(result.table_rows("widgets"), ())
        row_rec = [r for r in result.flat_records() if r.kind == "row"][0]
        self.assertEqual(row_rec.status, "failed")
        self.assertEqual(row_rec.detail["policy"], Policy.ROW.name)

    def test_delete_missing_row_rejected(self) -> None:
        script = Script(
            schema=_schema(),
            triggers=(),
            statements=(delete_row("widgets", {"id": 404}),),
        )
        result = Engine().run(script)
        self.assertEqual(result.outcome, "committed")
        self.assertEqual(result.table_rows("widgets"), ())

    def test_unknown_column_rejected(self) -> None:
        script = Script(
            schema=_schema(),
            triggers=(),
            statements=(insert_row("widgets",
                                   {"id": 1, "name": "a",
                                    "qty": 1, "bogus": 9}),),
        )
        result = Engine().run(script)
        self.assertEqual(result.table_rows("widgets"), ())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
