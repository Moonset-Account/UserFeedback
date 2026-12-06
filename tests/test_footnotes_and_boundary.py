"""脚注归属规则与边界情况测试。"""

import unittest

from evidence_compare import ComparisonOptions, Scenario, compare
from evidence_compare.footnotes import enumerate_chains
from evidence_compare.factory import ScenarioBuilder


class FootnoteRenumberingFormsTests(unittest.TestCase):
    def test_circled_number_labels_are_matched_verbatim_per_column(self):
        # 同一页三栏，注号分别用 ①/② 风格且每栏重新编号。
        b = ScenarioBuilder(title="注号形式与三栏重编")
        b.block("c1", 1, 1, "C1", "甲条款①。")
        b.block("c2", 1, 2, "C2", "乙条款①。")
        b.block("c3", 1, 3, "C3", "丙条款②。")
        b.column(1, 1, ["c1"])
        b.column(1, 2, ["c2"])
        b.column(1, 3, ["c3"])
        b.anchor("a1", "c1", "①", marker="①")
        b.anchor("a2", "c2", "①", marker="①")
        b.anchor("a3", "c3", "②", marker="②")
        b.footnote("f1", 1, 1, "F1", "甲栏①注文", label="①", note_id="N_JIA")
        b.footnote("f2", 1, 2, "F2", "乙栏①注文", label="①", note_id="N_YI")
        b.footnote("f3", 1, 3, "F3", "丙栏②注文", label="②", note_id="N_BING")
        b.declaration("D1", "甲条款①。", ["N_JIA"])
        b.declaration("D2", "乙条款①。", ["N_YI"])
        b.declaration("D3", "丙条款②。", ["N_BING"])
        report = compare(b.build())
        self.assertTrue(report.feasible, report.diagnostics)
        by_id = {a.declaration_id: a for a in report.determined}
        self.assertEqual(
            [r.note_id for r in by_id["D1"].footnote_resolutions], ["N_JIA"]
        )
        self.assertEqual(
            [r.note_id for r in by_id["D2"].footnote_resolutions], ["N_YI"]
        )
        self.assertEqual(
            [r.note_id for r in by_id["D3"].footnote_resolutions], ["N_BING"]
        )
        # D2 的链首必须在第2栏，而不是同页第1栏的同名注号。
        self.assertEqual(by_id["D2"].footnote_resolutions[0].chain.head_locator.column, 2)

    def test_chain_enumeration_follows_footnote_edges_and_dedupes(self):
        b = ScenarioBuilder()
        b.footnote("h", 1, 1, "FH", "head", label="1", note_id="N")
        b.footnote("m", 2, 1, "FM", "mid")
        b.footnote("t", 2, 1, "FT", "tail")
        b.edge("fe1", "h", "m", kind="footnote")
        b.edge("fe2", "m", "t", kind="footnote")
        b.declaration("D0", "", [])  # 结构校验要求至少一项声明
        scenario = b.build()
        chains = enumerate_chains(scenario)
        seq_sets = {c.fragment_ids for c in chains}
        self.assertIn(("h",), seq_sets)
        self.assertIn(("h", "m"), seq_sets)
        self.assertIn(("h", "m", "t"), seq_sets)
        long_chain = next(c for c in chains if c.fragment_ids == ("h", "m", "t"))
        self.assertEqual(long_chain.edge_ids, ("fe1", "fe2"))
        self.assertEqual(long_chain.note_id, "N")
        self.assertEqual(long_chain.full_text, "headmidtail")

    def test_namespace_flag_relaxes_column_matching(self):
        # 锚点在第1栏，注号链物理位于第2栏；严格模式失败，放宽后成功。
        data = {
            "blocks": [{"id": "b1", "page": 1, "column": 1, "box": "A1", "text": "正文[1]。"}],
            "anchors": [{"id": "a1", "block_id": "b1", "label": "1", "marker": "[1]"}],
            "footnotes": [{"id": "f1", "page": 1, "column": 2, "box": "F2",
                           "label": "1", "note_id": "N_X", "text": "注"}],
            "declarations": [{"id": "D1", "text": "正文[1]。", "references": ["N_X"]}],
        }
        strict = compare(Scenario.from_dict(data))
        self.assertFalse(strict.feasible)
        relaxed = Scenario.from_dict(data)
        relaxed.options = ComparisonOptions(require_same_column_namespace=False)
        report = compare(relaxed)
        self.assertTrue(report.feasible, report.diagnostics)
        self.assertEqual(report.determined[0].footnote_resolutions[0].note_id, "N_X")


class BoundaryTests(unittest.TestCase):
    def test_single_block_declaration_is_minimal_span(self):
        b = ScenarioBuilder()
        b.block("only", 9, 7, "Z9", "一句话声明。")
        b.column(9, 7, ["only"])
        b.declaration("D", "一句话声明。", [])
        report = compare(b.build())
        self.assertTrue(report.feasible, report.diagnostics)
        attr = report.determined[0]
        self.assertEqual(attr.block_ids, ("only",))
        self.assertEqual((attr.primary.page, attr.primary.column, attr.primary.box), (9, 7, "Z9"))

    def test_exact_verbatim_is_case_and_punctuation_sensitive(self):
        b = ScenarioBuilder()
        b.block("b1", 1, 1, "A", "ABC，123。")
        b.declaration("D", "abc，123。", [])  # 大小写不同 → 不可逐字还原
        report = compare(b.build())
        self.assertFalse(report.feasible)
        self.assertIn("D", " ".join(report.diagnostics))

    def test_solution_cap_marks_enumeration_incomplete_honestly(self):
        from evidence_compare.factory import comprehensive_scenario

        scenario = comprehensive_scenario()
        scenario.options = ComparisonOptions(max_solutions=1)
        report = compare(scenario)
        self.assertTrue(report.feasible)
        self.assertEqual(report.solution_count, 1)
        self.assertFalse(report.complete)
        self.assertTrue(report.truncated)
        self.assertTrue(any("上限" in w for w in report.warnings))

    def test_empty_declaration_text_supported(self):
        b = ScenarioBuilder()
        b.declaration("EMPTY", "", [])
        report = compare(b.build())
        self.assertTrue(report.feasible, report.diagnostics)
        self.assertEqual(report.determined[0].declaration_id, "EMPTY")
        self.assertEqual(report.determined[0].block_ids, ())


if __name__ == "__main__":
    unittest.main()
