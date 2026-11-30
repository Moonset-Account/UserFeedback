"""输入模型校验与报告渲染测试。"""

import unittest

from trigger_engine import (
    BEFORE,
    Engine,
    INSERT,
    Schema,
    Script,
    TableSpec,
    Trigger,
    delete_row,
    insert_row,
    render_report,
    update_row,
)
from trigger_engine.model import Statement
from trigger_engine.records import ExecRecord, ExecutionResult


class ModelValidationTests(unittest.TestCase):
    def test_tablespec_adds_key_column_and_rejects_duplicates(self) -> None:
        spec = TableSpec("t", ("name",))
        self.assertEqual(spec.columns, ("id", "name"))
        with self.assertRaises(ValueError):
            TableSpec("t", ("id", "id"))

    def test_schema_rejects_unknown_table_and_duplicate(self) -> None:
        schema = Schema([TableSpec("t", ("v",))])
        self.assertIn("t", schema)
        with self.assertRaises(KeyError):
            schema.get("missing")
        with self.assertRaises(ValueError):
            Schema([TableSpec("t", ("v",)), TableSpec("t", ("v",))])

    def test_statement_requires_rows_and_valid_op(self) -> None:
        with self.assertRaises(ValueError):
            Statement("BOGUS", "t", ({"id": 1},))
        with self.assertRaises(ValueError):
            insert_row("t")  # 无行
        with self.assertRaises(TypeError):
            insert_row("t", "not-a-mapping")  # type: ignore[arg-type]

    def test_builders_construct_expected_ops(self) -> None:
        self.assertEqual(insert_row("t", {"id": 1}).op, INSERT)
        self.assertEqual(update_row("t", {"id": 1}).op, "UPDATE")
        self.assertEqual(delete_row("t", {"id": 1}).op, "DELETE")

    def test_trigger_validation(self) -> None:
        with self.assertRaises(ValueError):
            Trigger(-1, "t", INSERT, BEFORE, lambda ctx: None)
        with self.assertRaises(ValueError):
            Trigger(1, "t", "BOGUS", BEFORE, lambda ctx: None)
        with self.assertRaises(ValueError):
            Trigger(1, "t", INSERT, "BOGUS", lambda ctx: None)
        with self.assertRaises(TypeError):
            Trigger(1, "t", INSERT, BEFORE, "not-callable")  # type: ignore[arg-type]

    def test_script_rejects_trigger_on_unknown_table(self) -> None:
        schema = Schema([TableSpec("t", ("v",))])
        trig = Trigger(1, "other", INSERT, BEFORE, lambda ctx: None)
        with self.assertRaises(ValueError):
            Script(schema=schema, triggers=(trig,), statements=())

    def test_initial_data_key_mismatch_rejected(self) -> None:
        schema = Schema([TableSpec("t", ("v",))])
        with self.assertRaises(ValueError):
            Script(
                schema=schema,
                triggers=(),
                statements=(),
                initial_data={"t": {1: {"id": 2, "v": "x"}}},
            )

    def test_initial_data_unknown_column_rejected(self) -> None:
        schema = Schema([TableSpec("t", ("v",))])
        with self.assertRaises(Exception):
            Script(
                schema=schema,
                triggers=(),
                statements=(),
                initial_data={"t": {1: {"id": 1, "v": "x",
                                        "bogus": 1}}},
            )


class RecordAndReporterTests(unittest.TestCase):
    def test_flat_and_tree_relationship(self) -> None:
        root = ExecRecord(0, "statement", "root")
        child = ExecRecord(1, "row", "child", parent_id=0)
        root.children.append(child)
        grand = ExecRecord(2, "trigger", "grand", parent_id=1)
        child.children.append(grand)
        flat = root.flat()
        self.assertEqual([r.node_id for r in flat], [0, 1, 2])
        serialized = root.to_dict()
        self.assertEqual(serialized["children"][0]["node_id"], 1)
        self.assertEqual(
            serialized["children"][0]["children"][0]["node_id"], 2
        )

    def test_mark_descendants_only_changes_fired_and_skipped(self) -> None:
        root = ExecRecord(0, "statement", "root")
        fired = ExecRecord(1, "row", "fired", parent_id=0)
        skipped = ExecRecord(2, "trigger", "skipped", parent_id=0,
                             status="skipped")
        already_failed = ExecRecord(3, "trigger", "failed",
                                    parent_id=0, status="failed",
                                    message="keep")
        root.children = [fired, skipped, already_failed]
        root.mark_descendants_rolled_back("reason")
        self.assertEqual(fired.status, "undone")
        self.assertEqual(skipped.status, "undone")
        self.assertEqual(already_failed.status, "failed")
        self.assertEqual(already_failed.message, "keep")

    def test_render_report_contains_tables_and_tree(self) -> None:
        schema = Schema([TableSpec("t", ("v",))])
        script = Script(
            schema=schema,
            triggers=(),
            statements=(insert_row("t", {"id": 1, "v": "x"}),),
        )
        result = Engine().run(script)
        text = render_report(result, title="单元测试报告")
        self.assertIn("单元测试报告", text)
        self.assertIn("最终表内容", text)
        self.assertIn("实际执行记录", text)
        self.assertIn("提交", text)
        self.assertIn("#0", text)

    def test_execution_result_table_rows_sorted(self) -> None:
        result = ExecutionResult(
            final_tables={
                "t": {
                    2: {"id": 2, "v": "b"},
                    1: {"id": 1, "v": "a"},
                }
            },
            records=[],
            outcome="committed",
        )
        self.assertEqual(
            [r["id"] for r in result.table_rows("t")], [1, 2]
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
