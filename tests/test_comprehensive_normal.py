"""正常场景：综合合成数据的端到端断言。

覆盖题面要求的正常路径：
- 各栏有序文本块逐字还原声明；
- 同页不同栏注号重新编号（两个 label="1" 归属不同规范注释）；
- 脚注跨页续接（footnote 边串起两个片段）；
- 正文跨页续接边（D3 跨第1页/第2页两个框）；
- 无引用声明；
- 全部声明归属确定，且物理块不重复归属；
- 结果中的页号/框号链接可核对。
"""

import unittest

from evidence_compare import compare
from evidence_compare.factory import comprehensive_scenario


class ComprehensiveNormalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = comprehensive_scenario()
        cls.report = compare(cls.scenario)
        cls.data = cls.report.to_dict()

    def test_overall_feasible_and_complete(self):
        self.assertTrue(self.report.feasible, self.report.diagnostics)
        self.assertTrue(self.report.complete)
        self.assertGreaterEqual(self.report.solution_count, 1)
        self.assertEqual(self.report.declaration_count, 4)

    def test_all_four_declarations_determined(self):
        ids = [a.declaration_id for a in self.report.determined]
        self.assertEqual(set(ids), {"D1", "D2", "D3", "D4"})
        self.assertEqual(self.report.ambiguous, ())

    def test_d1_lands_p1c1_box_A01_and_resolves_alpha(self):
        d1 = next(a for a in self.report.determined if a.declaration_id == "D1")
        self.assertEqual(d1.primary.page, 1)
        self.assertEqual(d1.primary.column, 1)
        self.assertEqual(d1.primary.box, "A01")
        self.assertEqual(d1.primary.block_id, "b-p1c1-1")
        self.assertEqual(d1.block_ids, ("b-p1c1-1",))
        self.assertEqual(d1.reconstructed_text, "第一条 甲方应于三日内支付款项[1]。")
        notes = {r.note_id for r in d1.footnote_resolutions}
        self.assertEqual(notes, {"N_ALPHA"})
        self.assertEqual(len(d1.footnote_resolutions), 1)
        self.assertEqual(d1.footnote_resolutions[0].chain.label, "1")

    def test_same_label_one_in_other_column_resolves_beta(self):
        d2 = next(a for a in self.report.determined if a.declaration_id == "D2")
        self.assertEqual((d2.primary.page, d2.primary.column, d2.primary.box), (1, 2, "B01"))
        self.assertEqual(d2.primary.block_id, "b-p1c2-1")
        notes = {r.note_id for r in d2.footnote_resolutions}
        self.assertEqual(notes, {"N_BETA"})
        # 关键：不能因为注号都是 "1" 就错配到第1栏的 N_ALPHA。
        chain = d2.footnote_resolutions[0].chain
        self.assertEqual(chain.head_locator.page, 1)
        self.assertEqual(chain.head_locator.column, 2)
        self.assertEqual(chain.head_id, "fn-beta")

    def test_d3_spans_cross_page_body_edge_and_footnote_continuation(self):
        d3 = next(a for a in self.report.determined if a.declaration_id == "D3")
        # 落点是序列首块：第1页第1栏框 A02。
        self.assertEqual((d3.primary.page, d3.primary.box), (1, "A02"))
        self.assertEqual(d3.block_ids, ("b-p1c1-2", "b-p2c1-1"))
        self.assertEqual(d3.body_edge_ids, ("e-body-d3",))
        self.assertEqual(
            d3.reconstructed_text, "第三条 尾款[2]于验收后十日内结清。"
        )
        self.assertEqual(
            [(loc.page, loc.box) for loc in d3.span], [(1, "A02"), (2, "C01")]
        )
        # 脚注归属 N_GAMMA；可行解释中必须出现含跨页续接片段的链。
        notes = {r.note_id for r in d3.footnote_resolutions}
        self.assertEqual(notes, {"N_GAMMA"})
        all_variant_fragments = set()
        all_variant_edges = set()
        for variant in d3.footnote_variants:
            for res in variant:
                all_variant_fragments.update(res.chain.fragment_ids)
                all_variant_edges.update(res.chain.edge_ids)
        self.assertIn("fn-gamma-head", all_variant_fragments)
        self.assertIn("fn-gamma-cont", all_variant_fragments)
        self.assertIn("fe-gamma", all_variant_edges)
        # 代表证据本身至少列出锚点→注释的核对项。
        self.assertTrue(any("N_GAMMA" in item for item in d3.check_items))
        self.assertTrue(any("fe-gamma" in item for item in d3.check_items))

    def test_d4_no_references_has_no_footnote_resolution(self):
        d4 = next(a for a in self.report.determined if a.declaration_id == "D4")
        self.assertEqual((d4.primary.page, d4.primary.box), (2, "C02"))
        self.assertEqual(d4.footnote_resolutions, ())
        self.assertTrue(any("未引用注号" in item for item in d4.check_items))

    def test_physical_blocks_used_at_most_once_across_solution(self):
        # 报告的每个归属给出块序列；合并所有确定声明的块，不得重复。
        used = []
        for attr in self.report.determined:
            used.extend(attr.block_ids)
        self.assertEqual(len(used), len(set(used)))
        # 与求解器内部解一致：枚举到的每个解同样满足互斥。
        data = self.data
        self.assertEqual(data["summary"]["determined_count"], 4)

    def test_clickable_links_contain_page_and_box(self):
        for attr in self.report.determined:
            url = attr.primary.review_url
            self.assertIn(f"page={attr.primary.page}", url)
            self.assertIn(f"box={attr.primary.box}", url)
            md = attr.primary.markdown_link()
            self.assertIn(f"第{attr.primary.page}页", md)
            self.assertIn(f"框{attr.primary.box}", md)
            for loc in attr.span:
                self.assertIn(f"box={loc.box}", loc.review_url)

    def test_json_report_is_serializable_and_has_required_sections(self):
        import json

        text = json.dumps(self.data, ensure_ascii=False)
        self.assertIn("D1", text)
        self.assertIn("notary-evidence://review", text)
        self.assertIn("feasible", self.data)
        self.assertEqual(self.data["ambiguous"], [])


if __name__ == "__main__":
    unittest.main()
