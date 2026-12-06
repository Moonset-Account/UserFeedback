"""Locator 可点击链接与 Scenario 解析/校验测试。"""

import json
import unittest

from evidence_compare import Locator, Scenario, ScenarioError, compare_dict
from evidence_compare.factory import ScenarioBuilder


class LocatorTests(unittest.TestCase):
    def setUp(self):
        self.loc = Locator(page=3, column=2, box="B-07", block_id="blk-3-2-7")

    def test_review_url_carries_page_column_box_and_block(self):
        url = self.loc.review_url
        self.assertTrue(url.startswith("notary-evidence://review?"))
        self.assertIn("page=3", url)
        self.assertIn("column=2", url)
        self.assertIn("box=B-07", url)
        self.assertIn("block=blk-3-2-7", url)

    def test_markdown_link_is_clickable_and_shows_page_box(self):
        md = self.loc.markdown_link()
        self.assertTrue(md.startswith("[第3页·第2栏·框B-07]("))
        self.assertIn("notary-evidence://review?", md)
        self.assertIn("page=3", md)
        self.assertIn("box=B-07", md)
        # 自定义链接文字也可指定。
        custom = self.loc.markdown_link("复核 P3/B07")
        self.assertIn("[复核 P3/B07](", custom)

    def test_box_is_stringified_in_dict(self):
        data = self.loc.to_dict()
        self.assertEqual(data["page"], 3)
        self.assertEqual(data["box"], "B-07")
        self.assertEqual(data["block_id"], "blk-3-2-7")
        self.assertIn("markdown_link", data)


class ScenarioParsingTests(unittest.TestCase):
    def test_builder_dict_roundtrip_and_column_order(self):
        scenario = (
            ScenarioBuilder("rt")
            .block("b1", 1, 1, "A1", "甲")
            .block("b2", 1, 1, "A2", "乙")
            .column(1, 1, ["b2", "b1"])  # 显式栏序与录入顺序不同
            .declaration("D1", "乙甲", [])
            .build()
        )
        self.assertEqual([b.id for b in scenario.column_blocks[(1, 1)]], ["b2", "b1"])
        # 显式栏序下 D1 = b2+b1 逐字还原。
        report = compare_dict(scenario.to_dict())
        self.assertTrue(report["feasible"], report["diagnostics"])
        self.assertEqual(report["determined"][0]["primary_locator"]["block_id"], "b2")

    def test_inline_columns_shape(self):
        data = {
            "columns": [
                {"page": 1, "column": 1, "blocks": [
                    {"id": "x1", "box": "X", "text": "内联块"}
                ]}
            ],
            "declarations": [{"id": "D", "text": "内联块"}],
        }
        scenario = Scenario.from_dict(data)
        self.assertIn("x1", scenario.block_by_id)
        report = compare_dict(data)
        self.assertTrue(report["feasible"], report["diagnostics"])

    def test_duplicate_block_id_raises(self):
        data = {
            "blocks": [
                {"id": "d", "page": 1, "column": 1, "box": "A", "text": "a"},
                {"id": "d", "page": 1, "column": 1, "box": "B", "text": "b"},
            ],
            "declarations": [{"id": "D", "text": "a"}],
        }
        with self.assertRaises(ScenarioError) as ctx:
            Scenario.from_dict(data)
        self.assertIn("重复", " ".join(ctx.exception.problems))

    def test_dangling_edge_and_bad_marker_reported(self):
        data = {
            "blocks": [{"id": "b1", "page": 1, "column": 1, "box": "A", "text": "正文"}],
            "edges": [{"id": "e1", "source": "b1", "target": "ghost", "kind": "body"}],
            "anchors": [{"id": "a1", "block_id": "b1", "label": "1", "marker": "[9]"}],
            "declarations": [{"id": "D", "text": "正文"}],
        }
        with self.assertRaises(ScenarioError) as ctx:
            Scenario.from_dict(data)
        problems = " ".join(ctx.exception.problems)
        self.assertIn("ghost", problems)
        self.assertIn("[9]", problems)

    def test_body_edge_cannot_connect_footnote(self):
        data = {
            "blocks": [{"id": "b1", "page": 1, "column": 1, "box": "A", "text": "正文"}],
            "footnotes": [{"id": "f1", "page": 1, "column": 1, "box": "F", "label": "1"}],
            "edges": [{"id": "e1", "source": "b1", "target": "f1", "kind": "body"}],
            "declarations": [{"id": "D", "text": "正文"}],
        }
        with self.assertRaises(ScenarioError) as ctx:
            Scenario.from_dict(data)
        self.assertIn("正文边", " ".join(ctx.exception.problems))

    def test_json_file_load(self, tmp_path=None):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "s.json"
            p.write_text(
                json.dumps(
                    {
                        "blocks": [{"id": "b1", "page": 1, "column": 1, "box": "A", "text": "ok"}],
                        "declarations": [{"id": "D", "text": "ok"}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            scenario = Scenario.from_json_file(p)
            self.assertEqual(scenario.declarations[0].id, "D")


if __name__ == "__main__":
    unittest.main()
