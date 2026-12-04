"""补扫清单在多封套场景下的行为测试。"""

from __future__ import annotations

import unittest

from sealing_audit import (
    INSUFFICIENT_EVIDENCE,
    audit_dict,
)

from tests._builders import make_problem


class RescanBehaviorTests(unittest.TestCase):
    def test_only_interior_ambiguous_envelope_lists_positions(self):
        # E1 三页：D1 的 p1<p2 与 D2 的 p3 交错，三种封内合法排列都满足
        # 前页签 {p1,p3}、后页签 {p2,p3}；其中一种与应有页序一致。
        # E2 单页 p4 被唯一页签钉死。
        pages = [
            ("p1", "D1", 1),
            ("p2", "D1", 2),
            ("p3", "D2", 1),
            ("p4", "D2", 2),
        ]
        data = make_problem(
            pages=pages,
            tab_candidates={
                "tFront": ["p1", "p3"],
                "tBack": ["p2", "p3"],
                "t4": ["p4"],
            },
            recipients=[
                ("r1", ["p1", "p2", "p3"]),
                ("r2", ["p4"]),
            ],
            envelopes=[
                ("E1", "tFront", "tBack", 3),
                ("E2", "t4", "t4", 1),
            ],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, INSUFFICIENT_EVIDENCE)
        self.assertEqual(result.compatible_packing_count, 3)
        self.assertEqual(result.correct_packing_count, 1)
        # E1 只有位置 2 是内部且含混；位置 3 是可见后页签，不补扫
        self.assertEqual(result.rescan_positions["E1"], (2,))
        # E2 单张封套没有内部位置
        self.assertEqual(result.rescan_positions["E2"], ())
        # 含混的首尾位置仍在结构化结果中保留可能实体页集合
        e1_back = result.envelope_positions["E1"][2]
        self.assertEqual(e1_back.possible_page_ids, ("p2", "p3"))
        self.assertEqual(e1_back.observed_tab, "tBack")
        e2 = result.envelope_positions["E2"][0]
        self.assertEqual(e2.possible_page_ids, ("p4",))
        self.assertEqual(e2.observed_tab, "t4|t4")

    def test_insufficient_evidence_may_have_no_rescan_when_only_tabs_visible(self):
        # 两张 2 张封套，含混只发生在首尾可见页签上，没有内部位置可补扫。
        data = make_problem(
            pages=[
                ("p1", "D1", 1),
                ("p2", "D1", 2),
                ("p3", "D2", 1),
                ("p4", "D2", 2),
            ],
            tab_candidates={
                "tA": ["p1", "p3"],
                "tB": ["p2", "p4"],
            },
            recipients=[
                ("r1", ["p1", "p2"]),
                ("r2", ["p3", "p4"]),
            ],
            envelopes=[
                ("E1", "tA", "tB", 2),
                ("E2", "tA", "tB", 2),
            ],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, INSUFFICIENT_EVIDENCE)
        self.assertEqual(result.rescan_positions, {"E1": (), "E2": ()})

    def test_fully_determined_envelope_has_empty_rescan_even_in_ambiguous_batch(self):
        # E1 两张单页被唯一页签完全钉死；E2 三页（D2 两页 + D3 一页）的首尾
        # 页签含混，正确装封与另一种交错都相容 -> 整体证据不足，但 E1 补扫为空。
        pages = [
            ("p1", "D1", 1),
            ("p2", "D1", 2),
            ("p3", "D2", 1),
            ("p4", "D2", 2),
            ("p5", "D3", 1),
        ]
        data = make_problem(
            pages=pages,
            tab_candidates={
                "t1": ["p1"],
                "t2": ["p2"],
                "tF": ["p3", "p5"],
                "tL": ["p4", "p5"],
            },
            recipients=[
                ("r1", ["p1", "p2"]),
                ("r2", ["p3", "p4", "p5"]),
            ],
            envelopes=[
                ("E1", "t1", "t2", 2),
                ("E2", "tF", "tL", 3),
            ],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, INSUFFICIENT_EVIDENCE)
        self.assertEqual(result.rescan_positions["E1"], ())
        for item in result.envelope_positions["E1"]:
            self.assertEqual(len(item.possible_page_ids), 1)
        # E2 的内部位置 2 含混，需要补扫
        self.assertEqual(result.rescan_positions["E2"], (2,))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
