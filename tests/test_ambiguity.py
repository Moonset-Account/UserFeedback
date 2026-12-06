"""歧义场景测试：所有可行解释中落点不唯一的声明必须给出两种
可核对的不同落点（页号+框号+可点击链接），而其余声明保持确定。"""

import unittest

from evidence_compare import compare, compare_dict
from evidence_compare.factory import ambiguity_scenario


class AmbiguityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = ambiguity_scenario()
        cls.report = compare(cls.scenario)
        cls.data = cls.report.to_dict()

    def test_report_feasible_with_two_global_interpretations(self):
        self.assertTrue(self.report.feasible, self.report.diagnostics)
        self.assertTrue(self.report.complete)
        # D_AMB 有两个互斥落点；D_FIX 唯一；脚注链无额外分叉。
        self.assertEqual(self.report.solution_count, 2)

    def test_d_amb_is_classified_ambiguous_with_two_alternatives(self):
        self.assertEqual(len(self.report.ambiguous), 1)
        amb = self.report.ambiguous[0]
        self.assertEqual(amb.declaration_id, "D_AMB")
        self.assertEqual(len(amb.alternatives), 2)
        self.assertGreaterEqual(amb.distinct_landing_count, 2)

    def test_two_alternatives_are_different_page_box_landings(self):
        amb = self.report.ambiguous[0]
        a1, a2 = amb.alternatives
        keys = {
            (a.primary.page, a.primary.column, a.primary.box, a.primary.block_id)
            for a in amb.alternatives
        }
        self.assertEqual(len(keys), 2, "两个候选落点必须是不同物理位置")
        pages_boxes = sorted((a.primary.page, a.primary.box) for a in amb.alternatives)
        self.assertEqual(pages_boxes, [(2, "X1"), (3, "Y1")])
        block_ids = {a.primary.block_id for a in amb.alternatives}
        self.assertEqual(block_ids, {"amb-x", "amb-y"})

    def test_each_alternative_is_verbatim_and_carrying_clickable_locator(self):
        amb = self.report.ambiguous[0]
        expected = "争议金额为人民币壹佰万元整[1]。"
        for alt in amb.alternatives:
            self.assertEqual(alt.reconstructed_text, expected)
            self.assertEqual(alt.block_ids, (alt.primary.block_id,))
            url = alt.primary.review_url
            self.assertIn(f"page={alt.primary.page}", url)
            self.assertIn(f"box={alt.primary.box}", url)
            self.assertIn(f"block={alt.primary.block_id}", url)
            md = alt.primary.markdown_link()
            self.assertIn(f"第{alt.primary.page}页", md)
            self.assertIn(f"框{alt.primary.box}", md)
            # 每个候选都给出脚注归属证据，且满足 D_AMB 的 references。
            self.assertEqual([r.note_id for r in alt.footnote_resolutions], ["N_AMB"])
            self.assertTrue(any("逐字拼接" in item for item in alt.check_items))

    def test_all_landings_listed_in_dict_with_links(self):
        amb_dict = self.data["ambiguous"][0]
        self.assertEqual(amb_dict["declaration_id"], "D_AMB")
        landings = amb_dict["all_landings"]
        self.assertEqual(len(landings), 2)
        for land in landings:
            self.assertTrue(land["review_url"].startswith("notary-evidence://review?"))
            self.assertIn("box=", land["review_url"])
            self.assertIn("markdown_link", land)
        # 两个候选在 JSON 中各自带可点击复核字段。
        for alt in amb_dict["alternatives"]:
            self.assertIn("clickable_review", alt)
            self.assertIn("primary_markdown", alt["clickable_review"])

    def test_d_fix_remains_determined_across_both_interpretations(self):
        determined_ids = {a.declaration_id for a in self.report.determined}
        self.assertEqual(determined_ids, {"D_FIX"})
        fix = self.report.determined[0]
        self.assertEqual((fix.primary.page, fix.primary.box), (4, "Z1"))
        self.assertEqual(fix.primary.block_id, "fix-z")
        self.assertEqual([r.note_id for r in fix.footnote_resolutions], ["N_FIX"])
        # 两个全局解释都包含 D_FIX 的同一归属。
        self.assertEqual(fix.supporting_solution_count, 2)

    def test_compare_dict_matches_object_report(self):
        data = compare_dict(self.scenario.to_dict())
        self.assertTrue(data["feasible"])
        self.assertEqual([a["declaration_id"] for a in data["ambiguous"]], ["D_AMB"])
        self.assertEqual([a["declaration_id"] for a in data["determined"]], ["D_FIX"])


if __name__ == "__main__":
    unittest.main()
