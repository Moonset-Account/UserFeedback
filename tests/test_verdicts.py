"""三种结论与冲突记录的端到端合成数据测试。"""

from __future__ import annotations

import unittest

from sealing_audit import (
    ALL_CORRECT,
    ALL_MISINSERTED,
    CONFLICT,
    INSUFFICIENT_EVIDENCE,
    audit_dict,
)

from tests._builders import PAGES_4, make_problem


class AllCorrectTests(unittest.TestCase):
    def test_unique_tabs_force_expected_packing(self):
        # 每个页签唯一对应一页，扫描记录恰好与应有页序一致。
        data = make_problem(
            pages=PAGES_4,
            tab_candidates={
                "t1": ["p1"], "t2": ["p2"], "t3": ["p3"], "t4": ["p4"],
            },
            recipients=[
                ("r1", ["p1", "p2"]),
                ("r2", ["p3", "p4"]),
            ],
            envelopes=[
                ("E1", "t1", "t2", 2),
                ("E2", "t3", "t4", 2),
            ],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, ALL_CORRECT)
        self.assertEqual(result.compatible_packing_count, 1)
        self.assertEqual(result.correct_packing_count, 1)
        self.assertEqual(result.misinserted_packing_count, 0)
        self.assertIsNone(result.conflict)
        # 每个位置都只有唯一可能实体页
        positions = result.envelope_positions["E1"]
        self.assertEqual(
            [item.possible_page_ids for item in positions],
            [("p1",), ("p2",)],
        )
        self.assertEqual(result.rescan_positions, {"E1": (), "E2": ()})

    def test_bundle_forces_correct_packing(self):
        # p1-p2 与 p3-p4 均为不可拆折页束。前页签含混（tA 可能是 p1/p3），
        # 但两个封套的后页签分别钉死 p2、p4；折页束不可拆 + 后页签把束归属
        # 唯一确定，原本含混的前页签位置也随之消歧。
        data = make_problem(
            pages=PAGES_4,
            tab_candidates={
                "tA": ["p1", "p3"],
                "t2": ["p2"],
                "t4": ["p4"],
            },
            recipients=[
                ("r1", ["p1", "p2"]),
                ("r2", ["p3", "p4"]),
            ],
            envelopes=[
                ("E1", "tA", "t2", 2),
                ("E2", "tA", "t4", 2),
            ],
            bundles=[
                ("b1", ["p1", "p2"]),
                ("b2", ["p3", "p4"]),
            ],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, ALL_CORRECT)
        self.assertEqual(result.compatible_packing_count, 1)
        self.assertEqual(result.correct_packing_count, 1)
        # 含混的前页签 tA 在 E1 被束约束消歧为 p1，在 E2 消歧为 p3
        self.assertEqual(
            result.envelope_positions["E1"][0].possible_page_ids, ("p1",)
        )
        self.assertEqual(
            result.envelope_positions["E2"][0].possible_page_ids, ("p3",)
        )

    def test_single_envelope_expected_order_uniquely_forced(self):
        # 单封套 3 张，首尾页签把首末页钉死，中间页唯一，装封只能正确。
        pages = [("p1", "D1", 1), ("p2", "D1", 2), ("p3", "D1", 3)]
        data = make_problem(
            pages=pages,
            tab_candidates={"t1": ["p1"], "t2": ["p2"], "t3": ["p3"]},
            recipients=[("r1", ["p1", "p2", "p3"])],
            envelopes=[("E1", "t1", "t3", 3)],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, ALL_CORRECT)
        self.assertEqual(result.compatible_packing_count, 1)


class AllMisinsertedTests(unittest.TestCase):
    def test_all_compatible_packings_violate_expected_order(self):
        # 两份文件各两页同封。封内必须各自保持页序，故合法序列只有 6 种交错。
        # 前页签钉死 p3（D2 首页）、后页签钉死 p2（D1 末页），可行交错共 2 种：
        # [p3,p1,p4,p2] 与 [p3,p4,p1,p2]，均与应有页序 [p1,p2,p3,p4] 不同。
        data = make_problem(
            pages=PAGES_4,
            tab_candidates={
                "tFront": ["p3"],
                "tBack": ["p2"],
            },
            recipients=[("r1", ["p1", "p2", "p3", "p4"])],
            envelopes=[("E1", "tFront", "tBack", 4)],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, ALL_MISINSERTED)
        self.assertEqual(result.compatible_packing_count, 2)
        self.assertEqual(result.correct_packing_count, 0)
        self.assertEqual(result.misinserted_packing_count, 2)
        self.assertIsNone(result.conflict)
        # 串封结论下不输出补扫清单
        self.assertEqual(result.rescan_positions, {"E1": ()})

    def test_two_envelopes_every_feasible_assignment_swaps_documents(self):
        # 两张单页封套，页签含混使两种指派都相容，但应有页序要求的指派
        # 被首尾页签排除 -> 只剩交叉串封这一种相容装封。
        pages = [("p1", "D1", 1), ("p3", "D2", 1)]
        data = make_problem(
            pages=pages,
            tab_candidates={"tX": ["p1", "p3"]},
            recipients=[("r1", ["p1"]), ("r2", ["p3"])],
            envelopes=[
                ("E1", "tX", "tX", 1),
                ("E2", "tX", "tX", 1),
            ],
        )
        # 两种指派都相容，其中一种正确，故先确认这里不是"全串封"，
        # 真正的全串封用更紧的页签构造：
        baseline = audit_dict(data)
        self.assertEqual(baseline.verdict, INSUFFICIENT_EVIDENCE)

        tight = make_problem(
            pages=pages,
            tab_candidates={
                "t1": ["p1"],
                "t3": ["p3"],
                "tx": ["p1", "p3"],
            },
            recipients=[("r1", ["p1"]), ("r2", ["p3"])],
            envelopes=[
                # E1 被钉死为 p3（应为 p1），E2 被钉死为 p1（应为 p3）
                ("E1", "t3", "t3", 1),
                ("E2", "t1", "t1", 1),
            ],
        )
        result = audit_dict(tight)
        self.assertEqual(result.verdict, ALL_MISINSERTED)
        self.assertEqual(result.compatible_packing_count, 1)
        self.assertEqual(result.correct_packing_count, 0)


class InsufficientEvidenceTests(unittest.TestCase):
    def test_ambiguous_two_page_envelopes_have_no_interior_rescan(self):
        # 4 页两个 2 张封套，页签两两含混；4 种相容装封中仅 1 种与应有页序一致。
        data = make_problem(
            pages=PAGES_4,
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
        self.assertEqual(result.compatible_packing_count, 4)
        self.assertEqual(result.correct_packing_count, 1)
        self.assertEqual(result.misinserted_packing_count, 3)
        # 每张封套只有首尾两个页签位置，没有可补扫的内部位置
        self.assertEqual(result.rescan_positions, {"E1": (), "E2": ()})
        # 但可能实体页集合仍如实反映含混
        e1_front = result.envelope_positions["E1"][0]
        self.assertEqual(e1_front.possible_page_ids, ("p1", "p3"))
        self.assertEqual(e1_front.observed_tab, "tA")

    def test_interior_ambiguity_produces_rescan_positions(self):
        # 单封套 4 页：两文件各两页，首尾页签只钉住首末候选集合，
        # 内部两个位置在 6 种保持页序的交错中归属不确定。
        data = make_problem(
            pages=PAGES_4,
            tab_candidates={
                "tFront": ["p1", "p3"],
                "tBack": ["p2", "p4"],
            },
            recipients=[("r1", ["p1", "p2", "p3", "p4"])],
            envelopes=[("E1", "tFront", "tBack", 4)],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, INSUFFICIENT_EVIDENCE)
        self.assertEqual(result.compatible_packing_count, 6)
        self.assertEqual(result.correct_packing_count, 1)
        # 位置 2、3 是内部页签位置，且在 6 种交错中各自都可能对应四张实体页
        # 中的任意一张 -> 两个内部位置都需要补扫
        self.assertEqual(result.rescan_positions, {"E1": (2, 3)})
        positions = result.envelope_positions["E1"]
        # 每个位置在 6 种交错中都可能出现两文件中的页：位置集合均为候选全集
        full_set = ("p1", "p2", "p3", "p4")
        self.assertEqual(positions[0].possible_page_ids, ("p1", "p3"))
        self.assertEqual(positions[1].possible_page_ids, full_set)
        self.assertEqual(positions[2].possible_page_ids, full_set)
        self.assertEqual(positions[3].possible_page_ids, ("p2", "p4"))
        # 首尾位置即使含混也不列入补扫（已可见）
        for item in (positions[0], positions[3]):
            self.assertNotIn(item.position, result.rescan_positions["E1"])
        # 单张封套的 observed_tab 同时记录前后页签
        single = make_problem(
            pages=[("p1", "D1", 1)],
            tab_candidates={"t1": ["p1"]},
            recipients=[("r1", ["p1"])],
            envelopes=[("E1", "t1", "t1", 1)],
        )
        single_result = audit_dict(single)
        self.assertEqual(
            single_result.envelope_positions["E1"][0].observed_tab, "t1|t1"
        )


class ConflictTests(unittest.TestCase):
    def test_tab_impossibility_is_recorded_as_conflict(self):
        # 封套要求 2 张且前页签唯一指向 p2，但同文件页序要求 p1 在前，
        # 没有任何可行排列。
        data = make_problem(
            pages=[("p1", "D1", 1), ("p2", "D1", 2)],
            tab_candidates={"t1": ["p1"], "t2": ["p2"]},
            recipients=[("r1", ["p1", "p2"])],
            envelopes=[("E1", "t2", "t1", 2)],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, CONFLICT)
        self.assertEqual(result.compatible_packing_count, 0)
        self.assertIsNotNone(result.conflict)
        self.assertEqual(result.conflict.reason_code, "no_compatible_packing")
        self.assertIn("E1", result.conflict.envelope_ids)
        self.assertEqual(result.envelope_positions, {})
        self.assertEqual(result.rescan_positions, {})

    def test_indivisible_bundle_too_large_for_every_envelope(self):
        # 3 页连续折页束无法进入任一只有 2 张容量的封套。
        pages = [
            ("p1", "D1", 1),
            ("p2", "D1", 2),
            ("p3", "D1", 3),
            ("p4", "D2", 1),
        ]
        data = make_problem(
            pages=pages,
            tab_candidates={
                "tFront": ["p1", "p4"],
                "tBack": ["p3", "p4"],
            },
            recipients=[
                ("r1", ["p1", "p2"]),
                ("r2", ["p3", "p4"]),
            ],
            envelopes=[
                ("E1", "tFront", "tBack", 2),
                ("E2", "tFront", "tBack", 2),
            ],
            bundles=[("b1", ["p1", "p2", "p3"])],
        )
        result = audit_dict(data)
        self.assertEqual(result.verdict, CONFLICT)
        self.assertEqual(result.compatible_packing_count, 0)
        self.assertIsNotNone(result.conflict)

    def test_bundle_split_across_envelopes_turns_expected_packing_impossible(self):
        # 折页束横跨两个封套的应有页序：正确装封不存在，
        # 但仍可能存在串封装封（结论应为全串封而非冲突）。
        pages = [
            ("p1", "D1", 1),
            ("p2", "D1", 2),
            ("p3", "D2", 1),
        ]
        data = make_problem(
            pages=pages,
            tab_candidates={"tX": ["p1", "p3"], "tY": ["p2", "p3"]},
            recipients=[
                ("r1", ["p1", "p3"]),
                ("r2", ["p2"]),
            ],
            envelopes=[
                ("E1", "tX", "tY", 2),
                ("E2", "tY", "tY", 1),
            ],
            bundles=[("b1", ["p1", "p2"])],
        )
        result = audit_dict(data)
        # 唯一相容装封：E1=[p1,p2]（整束），E2=[p3]，与应有页序不同
        self.assertEqual(result.compatible_packing_count, 1)
        self.assertEqual(result.correct_packing_count, 0)
        self.assertEqual(result.verdict, ALL_MISINSERTED)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
