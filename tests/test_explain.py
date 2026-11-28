"""两次部分拆封的许可解释与多对象独立计数测试。"""

import unittest

from custody_state import OperationError
from tests._helpers import build_ledger


class TestExplainGrant(unittest.TestCase):
    def test_two_partial_unsealings_explain_remaining_and_exhaustion(self):
        """用两次部分拆封的记录解释“仍足够”与“已用尽”。"""
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 2),
            ("g-inner", "alice", "inner", 2),
        ])

        # 第一次部分拆封：只开外袋，取放后重新加封。
        ledger.open_layer("outer", "alice", ["witness-a"])
        ledger.replace_seal("outer", "r-o1", "seal-outer-2")

        explanation_outer = ledger.explain_grant("g-outer")
        self.assertEqual(explanation_outer["status"], "sufficient")
        self.assertTrue(explanation_outer["sufficient"])
        self.assertEqual(explanation_outer["used"], 1)
        self.assertEqual(explanation_outer["remaining"], 1)
        self.assertEqual(explanation_outer["counts_from_logs"], 1)
        self.assertEqual(explanation_outer["consumptions"][0]["sequence"], 1)
        self.assertEqual(explanation_outer["consumptions"][0]["broken_seal"], "init:outer")

        # 内袋许可从未被触碰，仍然足额。
        explanation_inner = ledger.explain_grant("g-inner")
        self.assertEqual(explanation_inner["used"], 0)
        self.assertEqual(explanation_inner["remaining"], 2)
        self.assertEqual(explanation_inner["counts_from_logs"], 0)

        # 第二次部分拆封：外袋、内袋都开到见证片，再逐层加封。
        ledger.open_layer("outer", "alice", ["witness-b"])
        ledger.open_layer("inner", "alice", ["witness-b"])
        ledger.replace_seal("inner", "r-i1", "seal-inner-2")
        ledger.replace_seal("outer", "r-o2", "seal-outer-3")

        outer_final = ledger.explain_grant("g-outer")
        self.assertEqual(outer_final["status"], "exhausted")
        self.assertFalse(outer_final["sufficient"])
        self.assertEqual(outer_final["used"], 2)
        self.assertEqual(len(outer_final["consumptions"]), 2)
        # 两次消耗分别对应两张不同封条，可与回执交叉核对。
        self.assertEqual(
            [c["broken_seal"] for c in outer_final["consumptions"]],
            ["init:outer", "seal-outer-2"],
        )

        # 内袋只在第二次部分拆封中被开了一次，所以仍剩一次。
        inner_final = ledger.explain_grant("g-inner")
        self.assertEqual(inner_final["status"], "sufficient")
        self.assertEqual(inner_final["used"], 1)
        self.assertEqual(inner_final["remaining"], 1)
        self.assertEqual(
            [c["sequence"] for c in inner_final["consumptions"]], [4]
        )

    def test_explain_unknown_grant_rejected(self):
        ledger = build_ledger()
        with self.assertRaises(OperationError):
            ledger.explain_grant("nope")

    def test_subjects_are_counted_independently(self):
        """不同授权对象在同一层的许可互不影响。"""
        ledger = build_ledger(grants=[
            ("g-alice", "alice", "outer", 1),
            ("g-bob", "bob", "outer", 2),
        ])
        ledger.open_layer("outer", "alice", ["witness-a"])
        snap = ledger.snapshot()
        self.assertEqual(snap["grants"]["g-alice"]["status"], "exhausted")
        self.assertEqual(snap["grants"]["g-bob"]["used"], 0)
        # 外袋先重新加封，bob 仍可凭自己的许可开封。
        ledger.replace_seal("outer", "r1", "seal-outer-2")
        ledger.open_layer("outer", "bob", ["witness-a"])
        snap = ledger.snapshot()
        self.assertEqual(snap["grants"]["g-bob"]["used"], 1)
        self.assertEqual(snap["grants"]["g-bob"]["remaining"], 1)
        # alice 已用尽；bob 许可仍有效，但外袋此刻处于拆开状态，
        # openable 矩阵同时反映“物理状态”和“许可状态”两个维度。
        matrix = snap["openable"]["outer"]
        self.assertFalse(matrix["alice"]["openable"])
        self.assertFalse(matrix["bob"]["openable"])
        self.assertTrue(
            any("没有剩余有效许可" in r for r in matrix["alice"]["reasons"])
        )
        self.assertEqual(matrix["bob"]["active_grants"], ["g-bob"])
        # 外袋重新加封后，bob 立即可打开，alice 仍不行。
        ledger.replace_seal("outer", "r3", "seal-outer-4")
        snap2 = ledger.snapshot()
        self.assertTrue(snap2["openable"]["outer"]["bob"]["openable"])
        self.assertFalse(snap2["openable"]["outer"]["alice"]["openable"])

        explanation = ledger.explain_grant("g-alice")
        self.assertEqual(explanation["status"], "exhausted")
        self.assertEqual(explanation["consumptions"][0]["subject"], "alice")

    def test_usage_by_subject_aggregation_in_snapshot(self):
        ledger = build_ledger(grants=[
            ("g-alice", "alice", "outer", 2),
            ("g-alice-2", "alice", "outer", 1),
            ("g-bob", "bob", "outer", 1),
        ])
        ledger.open_layer("outer", "alice", ["witness-a"])
        ledger.replace_seal("outer", "r1", "seal-o2")
        ledger.open_layer("outer", "alice", ["witness-a"], grant_id="g-alice-2")
        ledger.replace_seal("outer", "r2", "seal-o3")
        ledger.open_layer("outer", "bob", ["witness-a"])
        usage = ledger.snapshot()["nodes"]["outer"]["usage_by_subject"]
        self.assertEqual(usage, {"alice": 2, "bob": 1})


if __name__ == "__main__":
    unittest.main()
