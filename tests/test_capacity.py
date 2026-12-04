"""材料上限（10 张）、跨封套拆分文件与页序冲突的边界测试。"""

from __future__ import annotations

import time
import unittest

from sealing_audit import (
    ALL_CORRECT,
    ALL_MISINSERTED,
    CONFLICT,
    INSUFFICIENT_EVIDENCE,
    audit_dict,
)

from tests._builders import make_problem


class CapacityTests(unittest.TestCase):
    def test_ten_page_worst_case_enumerates_ten_factorial(self):
        # 10 个独立文件、页签完全含混、单封套：相容装封即 10! 个全排列。
        pages = [(f"p{i}", f"D{i}", 1) for i in range(1, 11)]
        data = make_problem(
            pages=pages,
            tab_candidates={"tX": [f"p{i}" for i in range(1, 11)]},
            recipients=[
                ("r1", [f"p{i}" for i in range(1, 11)]),
            ],
            envelopes=[("E1", "tX", "tX", 10)],
        )
        start = time.perf_counter()
        result = audit_dict(data)
        elapsed = time.perf_counter() - start
        self.assertEqual(result.compatible_packing_count, 3_628_800)
        self.assertEqual(result.correct_packing_count, 1)
        self.assertEqual(result.verdict, INSUFFICIENT_EVIDENCE)
        # 记忆化 DP 必须在材料上限内快速完成（宽松上限，留足 CI 余量）
        self.assertLess(elapsed, 5.0)
        # 内部 8 个位置全部含混，都需要补扫
        self.assertEqual(result.rescan_positions["E1"], tuple(range(2, 10)))

    def test_ten_pages_split_across_envelopes_with_bundle(self):
        # 6 页材料：D1 三页 + D2 三页，其中 D1 的 p2-p3 是不可拆折页束。
        # 用唯一页签把每个封套的首末单元钉死，装封被唯一确定且与应有页序一致：
        # E1=[p1, 束(p2,p3)]，E2=[p4,p5,p6]。
        pages = [
            ("p1", "D1", 1),
            ("p2", "D1", 2),
            ("p3", "D1", 3),
            ("p4", "D2", 1),
            ("p5", "D2", 2),
            ("p6", "D2", 3),
        ]
        data = make_problem(
            pages=pages,
            tab_candidates={
                "t1": ["p1"],
                "t3": ["p3"],
                "t4": ["p4"],
                "t6": ["p6"],
            },
            recipients=[
                ("r1", ["p1", "p2", "p3"]),
                ("r2", ["p4", "p5", "p6"]),
            ],
            envelopes=[
                ("E1", "t1", "t3", 3),
                ("E2", "t4", "t6", 3),
            ],
            bundles=[("b1", ["p2", "p3"])],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, ALL_CORRECT)
        self.assertEqual(result.compatible_packing_count, 1)
        self.assertEqual(result.correct_packing_count, 1)
        # 折页束整体落位：E1 位置 2、3 分别只能是束内的 p2、p3
        self.assertEqual(
            result.envelope_positions["E1"][1].possible_page_ids, ("p2",)
        )
        self.assertEqual(
            result.envelope_positions["E1"][2].possible_page_ids, ("p3",)
        )

    def test_same_document_split_across_envelopes_is_allowed(self):
        # 同一文件的页可以拆到不同封套；跨封套不要求全局页序，只要求封内有序。
        # 唯一页签把 E1 钉死为 p3、E2 钉死为 [p1,p2]，与应有页序一致。
        pages = [("p1", "D1", 1), ("p2", "D1", 2), ("p3", "D1", 3)]
        data = make_problem(
            pages=pages,
            tab_candidates={
                "t1": ["p1"],
                "t2": ["p2"],
                "t3": ["p3"],
            },
            recipients=[
                ("r1", ["p3"]),
                ("r2", ["p1", "p2"]),
            ],
            envelopes=[
                ("E1", "t3", "t3", 1),
                ("E2", "t1", "t2", 2),
            ],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, ALL_CORRECT)
        self.assertEqual(result.compatible_packing_count, 1)
        self.assertEqual(
            result.envelope_positions["E1"][0].possible_page_ids, ("p3",)
        )
        self.assertEqual(
            [item.possible_page_ids for item in result.envelope_positions["E2"]],
            [("p1",), ("p2",)],
        )

    def test_within_envelope_order_violation_is_conflict(self):
        # 单封套两页同文件，前页签钉死 p2、后页签钉死 p1，
        # 封内页序约束下不存在可行排列。
        pages = [("p1", "D1", 1), ("p2", "D1", 2)]
        data = make_problem(
            pages=pages,
            tab_candidates={"t1": ["p1"], "t2": ["p2"]},
            recipients=[("r1", ["p1", "p2"])],
            envelopes=[("E1", "t2", "t1", 2)],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, CONFLICT)
        self.assertEqual(result.compatible_packing_count, 0)
        self.assertIsNotNone(result.conflict)

    def test_single_sheet_envelope_front_and_back_same_tab(self):
        data = make_problem(
            pages=[("p1", "D1", 1)],
            tab_candidates={"t1": ["p1"]},
            recipients=[("r1", ["p1"])],
            envelopes=[("E1", "t1", "t1", 1)],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, ALL_CORRECT)
        item = result.envelope_positions["E1"][0]
        self.assertEqual(item.observed_tab, "t1|t1")
        self.assertEqual(result.rescan_positions, {"E1": ()})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
