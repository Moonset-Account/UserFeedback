"""补充交错/分支覆盖：

1. 同一尾块有两条候选跨页边，两个同文首块分别位于不同页 →
   同一声明存在两种完整归属（主落点相同、续接框不同），报告给出
   两个可核对的不同物理框序列。
2. 同一栏内两项声明先后引用同一条脚注链（注号复用）→ 链可被多个
   声明引用，但物理正文块仍严格互斥。
3. 小规模压力冒烟：多声明 + 候选边，求解应快速完整结束。
"""

import time
import unittest

from evidence_compare import ComparisonOptions, compare
from evidence_compare.factory import ScenarioBuilder


class EdgeBranchAmbiguityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        b = ScenarioBuilder(title="候选边分叉歧义")
        b.block("tail", 1, 1, "T0", "合同总金额为人民币")
        b.column(1, 1, ["tail"])
        # 两个物理位置上的续接首块文本完全相同（竞争的定位记录）。
        b.block("head-a", 2, 1, "H1", "壹万元整。")
        b.column(2, 1, ["head-a"])
        b.block("head-b", 3, 1, "H2", "壹万元整。")
        b.column(3, 1, ["head-b"])
        b.edge("e-a", "tail", "head-a", kind="body")
        b.edge("e-b", "tail", "head-b", kind="body")
        b.declaration("D_BRANCH", "合同总金额为人民币壹万元整。", [])
        cls.report = compare(b.build())

    def test_two_attributions_via_two_edges(self):
        self.assertTrue(self.report.feasible, self.report.diagnostics)
        self.assertEqual(self.report.solution_count, 2)
        self.assertEqual(len(self.report.ambiguous), 1)
        amb = self.report.ambiguous[0]
        self.assertEqual(amb.distinct_attribution_count, 2)
        # 两个归属的主落点（尾块）相同。
        self.assertEqual(amb.distinct_landing_count, 1)
        self.assertEqual(len(amb.alternatives), 2)
        tails = {a.primary.block_id for a in amb.alternatives}
        self.assertEqual(tails, {"tail"})

    def test_alternatives_differ_in_continuation_boxes_with_links(self):
        amb = self.report.ambiguous[0]
        second_locs = []
        for alt in amb.alternatives:
            self.assertEqual(len(alt.span), 2)
            self.assertEqual(alt.block_ids[0], "tail")
            second_locs.append(alt.span[1])
            for loc in alt.span:
                self.assertIn(f"box={loc.box}", loc.review_url)
        boxes = {(loc.page, loc.box, loc.block_id) for loc in second_locs}
        self.assertEqual(
            boxes, {(2, "H1", "head-a"), (3, "H2", "head-b")}
        )
        # 每条候选各自声明所用的边。
        edge_sets = {tuple(a.body_edge_ids) for a in amb.alternatives}
        self.assertEqual(edge_sets, {("e-a",), ("e-b",)})


class FootnoteChainReuseTests(unittest.TestCase):
    def test_same_chain_reused_by_two_declarations_in_one_column(self):
        b = ScenarioBuilder(title="脚注链复用")
        b.block("d1-block", 1, 1, "A1", "第一项[1]。")
        b.block("d2-block", 1, 1, "A2", "第二项[1]。")
        b.column(1, 1, ["d1-block", "d2-block"])
        b.anchor("a1", "d1-block", "1", marker="[1]")
        b.anchor("a2", "d2-block", "1", marker="[1]")
        b.footnote("fn-shared", 1, 1, "F1", "两处引用的同一条注释。", label="1", note_id="N_SHARED")
        b.declaration("D1", "第一项[1]。", ["N_SHARED"])
        b.declaration("D2", "第二项[1]。", ["N_SHARED"])
        report = compare(b.build())
        self.assertTrue(report.feasible, report.diagnostics)
        self.assertEqual(report.solution_count, 1)
        by_id = {a.declaration_id: a for a in report.determined}
        self.assertEqual(
            by_id["D1"].footnote_resolutions[0].chain.chain_id,
            by_id["D2"].footnote_resolutions[0].chain.chain_id,
        )
        # 正文块仍然互斥：D1 用 A1，D2 用 A2。
        used = by_id["D1"].block_ids + by_id["D2"].block_ids
        self.assertEqual(len(used), len(set(used)))


class ScaleSmokeTests(unittest.TestCase):
    def test_twenty_declarations_with_candidate_edges_finish_fast(self):
        b = ScenarioBuilder(title="规模冒烟")
        n = 20
        for i in range(n):
            page_tail = 2 * i + 1
            page_head = 2 * i + 2
            b.block(f"tail-{i}", page_tail, 1, f"T{i:02d}", f"第{i}条前缀内容")
            b.block(f"head-{i}", page_head, 1, f"H{i:02d}", f"后缀{i}。")
            b.column(page_tail, 1, [f"tail-{i}"])
            b.column(page_head, 1, [f"head-{i}"])
            b.edge(f"e-{i}", f"tail-{i}", f"head-{i}")
            b.declaration(f"D{i}", f"第{i}条前缀内容后缀{i}。", [])
        scenario = b.build()
        scenario.options = ComparisonOptions(max_solutions=100000, max_span_blocks=8)
        start = time.perf_counter()
        report = compare(scenario)
        elapsed = time.perf_counter() - start
        self.assertTrue(report.feasible, report.diagnostics[:2])
        self.assertEqual(len(report.determined), n)
        self.assertTrue(report.complete)
        self.assertLess(elapsed, 10.0, f"求解耗时过长: {elapsed:.2f}s")


if __name__ == "__main__":
    unittest.main()
