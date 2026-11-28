"""开封许可独立计次、祖先门控与状态快照测试。"""

import unittest

from custody_state import OperationError
from tests._helpers import build_ledger


class TestOpening(unittest.TestCase):
    def test_open_outer_does_not_consume_inner_grant(self):
        """题面核心：开外袋不顺带消耗内袋的开封许可。"""
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 1),
            ("g-inner", "alice", "inner", 2),
        ])
        before = ledger.snapshot()
        self.assertEqual(before["grants"]["g-outer"]["used"], 0)
        self.assertEqual(before["grants"]["g-inner"]["used"], 0)
        self.assertTrue(before["openable"]["outer"]["alice"]["openable"])
        # 内袋祖先外袋仍加封，暂不可打开。
        self.assertFalse(before["openable"]["inner"]["alice"]["openable"])

        res = ledger.open_layer("outer", "alice", ["witness-a"])
        after = ledger.snapshot()
        self.assertEqual(res["broken_seal"], "init:outer")
        self.assertEqual(after["grants"]["g-outer"]["used"], 1)
        self.assertEqual(after["grants"]["g-outer"]["status"], "exhausted")
        # 内袋许可一次都没被动过。
        self.assertEqual(after["grants"]["g-inner"]["used"], 0)
        self.assertEqual(after["grants"]["g-inner"]["remaining"], 2)
        self.assertFalse(after["nodes"]["outer"]["sealed"])
        self.assertIsNone(after["nodes"]["outer"]["current_seal"])
        # 外袋拆开后，内袋变为可打开。
        self.assertTrue(after["openable"]["inner"]["alice"]["openable"])

    def test_cannot_open_inner_while_outer_sealed(self):
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 2),
            ("g-inner", "alice", "inner", 2),
        ])
        with self.assertRaises(OperationError):
            ledger.open_layer("inner", "alice", ["witness-a"])
        # 被拒绝后许可计数不变。
        self.assertEqual(ledger.snapshot()["grants"]["g-inner"]["used"], 0)
        self.assertEqual(ledger.history(), [])

    def test_grant_exhaustion_blocks_next_open(self):
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 2),
            ("g-inner", "alice", "inner", 1),
        ])
        ledger.open_layer("outer", "alice", ["witness-a"])
        ledger.open_layer("inner", "alice", ["witness-a"])
        snap = ledger.snapshot()
        self.assertEqual(snap["grants"]["g-inner"]["status"], "exhausted")
        self.assertFalse(snap["openable"]["inner"]["alice"]["openable"])
        with self.assertRaises(OperationError):
            # 即便内袋重新加封，许可用尽也打不开。
            ledger.replace_seal("outer", "r1", "seal-outer-2")
            ledger.replace_seal("inner", "r2", "seal-inner-2")
            ledger.open_layer("outer", "alice", ["witness-a"])
            ledger.open_layer("inner", "alice", ["witness-a"])
        # 外袋第二次开封已成功，内袋被拒绝：各层计数独立。
        snap2 = ledger.snapshot()
        self.assertEqual(snap2["grants"]["g-outer"]["used"], 2)
        self.assertEqual(snap2["grants"]["g-inner"]["used"], 1)

    def test_signoff_requirements(self):
        ledger = build_ledger(grants=[("g-outer", "alice", "outer", 2)])
        with self.assertRaises(OperationError):
            ledger.open_layer("outer", "alice", [])
        with self.assertRaises(OperationError):
            ledger.open_layer("outer", "alice", ["nobody"])
        with self.assertRaises(OperationError):
            ledger.open_layer("outer", "alice", ["witness-a", "witness-a"])
        self.assertEqual(ledger.history(), [])
        ledger.open_layer("outer", "alice", ["witness-a", "witness-b"])
        self.assertEqual(
            ledger.history()[0]["result"]["signoffs"], ["witness-a", "witness-b"]
        )

    def test_open_already_open_bag_rejected(self):
        ledger = build_ledger(grants=[("g-outer", "alice", "outer", 3)])
        ledger.open_layer("outer", "alice", ["witness-a"])
        with self.assertRaises(OperationError):
            ledger.open_layer("outer", "alice", ["witness-a"])

    def test_specific_grant_id_selection(self):
        ledger = build_ledger(grants=[
            ("g1", "alice", "outer", 1),
            ("g2", "alice", "outer", 3),
        ])
        # 指定用 g2，g1 的次数保持不变。
        ledger.open_layer("outer", "alice", ["witness-a"], grant_id="g2")
        snap = ledger.snapshot()
        self.assertEqual(snap["grants"]["g1"]["used"], 0)
        self.assertEqual(snap["grants"]["g2"]["used"], 1)
        # 自动选择时取第一个仍有效的许可（g1 排在前面）。
        ledger.replace_seal("outer", "r1", "seal-o2")
        ledger.open_layer("outer", "alice", ["witness-a"])
        snap = ledger.snapshot()
        self.assertEqual(snap["grants"]["g1"]["used"], 1)
        self.assertEqual(snap["grants"]["g1"]["status"], "exhausted")
        # 再下一次自动落到 g2。
        ledger.replace_seal("outer", "r2", "seal-o3")
        ledger.open_layer("outer", "alice", ["witness-a"])
        self.assertEqual(ledger.snapshot()["grants"]["g2"]["used"], 2)

    def test_wrong_subject_or_layer_grant_rejected(self):
        ledger = build_ledger(grants=[("g1", "alice", "outer", 2)])
        with self.assertRaises(OperationError):
            ledger.open_layer("outer", "bob", ["witness-a"], grant_id="g1")
        with self.assertRaises(OperationError):
            ledger.open_layer("outer", "alice", ["witness-a"], grant_id="missing")
        with self.assertRaises(OperationError):
            ledger.open_layer("inner", "alice", ["witness-a"], grant_id="g1")

    def test_log_carries_before_and_after_snapshots(self):
        ledger = build_ledger(grants=[("g-outer", "alice", "outer", 2)])
        ledger.open_layer("outer", "alice", ["witness-a"])
        entry = ledger.history()[0]
        self.assertEqual(entry["operation"], "open_layer")
        self.assertTrue(entry["before"]["nodes"]["outer"]["sealed"])
        self.assertFalse(entry["after"]["nodes"]["outer"]["sealed"])
        self.assertEqual(entry["before"]["grants"]["g-outer"]["used"], 0)
        self.assertEqual(entry["after"]["grants"]["g-outer"]["used"], 1)
        self.assertEqual(entry["after"]["sequence"], 1)


if __name__ == "__main__":
    unittest.main()
