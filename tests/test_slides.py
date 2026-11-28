"""见证片临时取出、归袋与途经袋层登记测试。"""

import unittest

from custody_state import OperationError
from tests._helpers import build_ledger


def open_all(ledger):
    ledger.open_layer("outer", "alice", ["witness-a"])
    ledger.open_layer("inner", "alice", ["witness-a"])


class TestWitnessSlide(unittest.TestCase):
    def test_remove_records_traversed_layers(self):
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 2),
            ("g-inner", "alice", "inner", 2),
        ])
        open_all(ledger)
        res = ledger.remove_witness_slide("slide", "alice", ["witness-a", "witness-b"])
        # 登记自己经过的袋层：外袋 -> 内袋。
        self.assertEqual(res["traversed_layers"], ["outer", "inner"])
        snap = ledger.snapshot()
        self.assertFalse(snap["nodes"]["slide"]["in_place"])
        # 取出动作本身不额外消耗许可。
        self.assertEqual(snap["grants"]["g-outer"]["used"], 1)
        self.assertEqual(snap["grants"]["g-inner"]["used"], 1)

    def test_remove_blocked_while_any_layer_sealed(self):
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 2),
            ("g-inner", "alice", "inner", 2),
        ])
        ledger.open_layer("outer", "alice", ["witness-a"])
        with self.assertRaises(OperationError):
            ledger.remove_witness_slide("slide", "alice", ["witness-a"])
        self.assertTrue(ledger.snapshot()["nodes"]["slide"]["in_place"])

    def test_double_remove_rejected(self):
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 2),
            ("g-inner", "alice", "inner", 2),
        ])
        open_all(ledger)
        ledger.remove_witness_slide("slide", "alice", ["witness-a"])
        with self.assertRaises(OperationError):
            ledger.remove_witness_slide("slide", "alice", ["witness-a"])

    def test_return_reseals_each_layer_with_separate_receipts(self):
        """归袋逐层加封，每张回执只对应一层。"""
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 2),
            ("g-inner", "alice", "inner", 2),
        ])
        open_all(ledger)
        ledger.remove_witness_slide("slide", "alice", ["witness-a"])

        res = ledger.return_witness_slide(
            "slide", "alice", ["witness-b"],
            new_seals={"inner": "seal-inner-2", "outer": "seal-outer-2"},
            receipt_ids={"inner": "r-inner", "outer": "r-outer"},
        )
        self.assertEqual([l["node_id"] for l in res["re_sealed"]], ["inner", "outer"])
        snap = ledger.snapshot()
        self.assertTrue(snap["nodes"]["slide"]["in_place"])
        self.assertEqual(snap["nodes"]["inner"]["current_seal"], "seal-inner-2")
        self.assertEqual(snap["nodes"]["outer"]["current_seal"], "seal-outer-2")
        self.assertTrue(snap["nodes"]["inner"]["sealed"])
        self.assertTrue(snap["nodes"]["outer"]["sealed"])
        # 两张回执分别绑定各自的袋层。
        by_id = {r["receipt_id"]: r for r in snap["receipts"]}
        self.assertEqual(by_id["r-inner"]["node_id"], "inner")
        self.assertEqual(by_id["r-outer"]["node_id"], "outer")
        # 归袋不消耗许可。
        self.assertEqual(snap["grants"]["g-inner"]["used"], 1)
        self.assertEqual(snap["grants"]["g-outer"]["used"], 1)

    def test_return_requires_complete_layer_coverage(self):
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 2),
            ("g-inner", "alice", "inner", 2),
        ])
        open_all(ledger)
        ledger.remove_witness_slide("slide", "alice", ["witness-a"])
        with self.assertRaises(OperationError):
            ledger.return_witness_slide(
                "slide", "alice", ["witness-a"],
                new_seals={"inner": "seal-inner-2"},
                receipt_ids={"inner": "r-inner"},
            )
        with self.assertRaises(OperationError):
            ledger.return_witness_slide(
                "slide", "alice", ["witness-a"],
                new_seals={"inner": "seal-inner-2", "outer": "seal-outer-2",
                           "ghost": "seal-x"},
                receipt_ids={"inner": "r-inner", "outer": "r-outer",
                             "ghost": "r-x"},
            )
        # 失败后见证片仍在袋外，袋层仍拆开。
        snap = ledger.snapshot()
        self.assertFalse(snap["nodes"]["slide"]["in_place"])
        self.assertFalse(snap["nodes"]["inner"]["sealed"])

    def test_return_without_remove_rejected(self):
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 2),
            ("g-inner", "alice", "inner", 2),
        ])
        with self.assertRaises(OperationError):
            ledger.return_witness_slide(
                "slide", "alice", ["witness-a"],
                new_seals={"inner": "seal-inner-2", "outer": "seal-outer-2"},
                receipt_ids={"inner": "r-inner", "outer": "r-outer"},
            )

    def test_signoff_required_for_slide_ops(self):
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 2),
            ("g-inner", "alice", "inner", 2),
        ])
        open_all(ledger)
        with self.assertRaises(OperationError):
            ledger.remove_witness_slide("slide", "alice", [])
        with self.assertRaises(OperationError):
            ledger.remove_witness_slide("slide", "alice", ["stranger"])


if __name__ == "__main__":
    unittest.main()
