"""封条更换回执、迟到重复回执与分层隔离测试。"""

import unittest

from custody_state import OperationError
from tests._helpers import build_ledger


class TestSealReplacement(unittest.TestCase):
    def test_receipt_only_changes_its_own_layer(self):
        """换过封条只影响对应一层，且不改变任何许可次数。"""
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 3),
            ("g-inner", "alice", "inner", 3),
        ])
        ledger.open_layer("outer", "alice", ["witness-a"])
        ledger.open_layer("inner", "alice", ["witness-a"])

        res = ledger.replace_seal("inner", "r-inner-1", "seal-inner-2")
        snap = ledger.snapshot()
        self.assertTrue(snap["nodes"]["inner"]["sealed"])
        self.assertEqual(snap["nodes"]["inner"]["current_seal"], "seal-inner-2")
        # 外袋仍处于拆开状态，回执只作用于内袋。
        self.assertFalse(snap["nodes"]["outer"]["sealed"])
        self.assertIsNone(snap["nodes"]["outer"]["current_seal"])
        # 许可次数完全不受换封条影响。
        self.assertEqual(snap["grants"]["g-outer"]["used"], 1)
        self.assertEqual(snap["grants"]["g-inner"]["used"], 1)
        self.assertEqual(res["old_seal"], "init:inner")

    def test_stale_receipt_with_wrong_old_seal_rejected(self):
        ledger = build_ledger(grants=[("g-outer", "alice", "outer", 2)])
        ledger.open_layer("outer", "alice", ["witness-a"])
        with self.assertRaises(OperationError):
            ledger.replace_seal("outer", "r-late", "seal-x", old_seal="seal-never-existed")
        # 正确的旧封条可以完成更换。
        ledger.replace_seal("outer", "r-ok", "seal-o2", old_seal="init:outer")
        self.assertTrue(ledger.snapshot()["nodes"]["outer"]["sealed"])

    def test_duplicate_receipt_id_is_idempotent(self):
        ledger = build_ledger(grants=[("g-outer", "alice", "outer", 2)])
        ledger.open_layer("outer", "alice", ["witness-a"])
        first = ledger.replace_seal("outer", "r-1", "seal-o2")
        self.assertFalse(first["duplicate"])

        # 同编号迟到的重复回执：忽略，不报错，不改变状态。
        second = ledger.replace_seal("outer", "r-1", "seal-o9", old_seal="init:outer")
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["new_seal"], "seal-o2")
        snap = ledger.snapshot()
        self.assertEqual(snap["nodes"]["outer"]["current_seal"], "seal-o2")
        self.assertEqual(len(snap["receipts"]), 1)
        # 开封 + 首次回执 + 重复回执，共三条审计记录；重复回执仍留痕。
        self.assertEqual(len(ledger.history()), 3)
        self.assertEqual(ledger.history()[-1]["operation"], "replace_seal")
        self.assertTrue(ledger.history()[-1]["result"]["duplicate"])

    def test_revoked_grant_not_revived_by_late_duplicate_receipt(self):
        """已撤销许可遇到迟到的重复回执不能复活。"""
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 3),
            ("g-inner", "alice", "inner", 3),
        ])
        ledger.open_layer("outer", "alice", ["witness-a"])
        receipt = ledger.replace_seal("outer", "r-1", "seal-o2")
        self.assertFalse(receipt["duplicate"])

        ledger.revoke_grant("g-outer")
        self.assertEqual(ledger.snapshot()["grants"]["g-outer"]["status"], "revoked")

        # 撤销之后，迟到的重复回执到达。
        dup = ledger.replace_seal("outer", "r-1", "seal-o2")
        self.assertTrue(dup["duplicate"])
        grant = ledger.snapshot()["grants"]["g-outer"]
        self.assertTrue(grant["revoked"])
        self.assertEqual(grant["remaining"], 0)
        self.assertEqual(grant["status"], "revoked")

        # 即便外袋再次被拆开（这里无有效许可，根本拆不开），撤销也不可恢复。
        with self.assertRaises(OperationError):
            ledger.open_layer("outer", "alice", ["witness-a"])
        explanation = ledger.explain_grant("g-outer")
        self.assertEqual(explanation["status"], "revoked")
        self.assertFalse(explanation["sufficient"])

    def test_revoke_idempotent(self):
        ledger = build_ledger(grants=[("g-outer", "alice", "outer", 1)])
        r1 = ledger.revoke_grant("g-outer")
        self.assertFalse(r1["already_revoked"])
        r2 = ledger.revoke_grant("g-outer")
        self.assertTrue(r2["already_revoked"])
        self.assertTrue(ledger.snapshot()["grants"]["g-outer"]["revoked"])

    def test_seal_reuse_rejected(self):
        ledger = build_ledger(grants=[
            ("g-outer", "alice", "outer", 4),
            ("g-inner", "alice", "inner", 4),
        ])
        ledger.open_layer("outer", "alice", ["witness-a"])
        # 初始封条编号不能复用。
        with self.assertRaises(OperationError):
            ledger.replace_seal("outer", "r-bad", "init:outer")
        ledger.replace_seal("outer", "r1", "shared-seal")
        # 外袋重新加封后，要再开内袋须先重新拆开外袋（祖先门控）。
        ledger.open_layer("outer", "alice", ["witness-a"])
        ledger.open_layer("inner", "alice", ["witness-a"])
        # 其他层已用过的封条编号也不能复用。
        with self.assertRaises(OperationError):
            ledger.replace_seal("inner", "r2", "shared-seal")
        ledger.replace_seal("inner", "r3", "seal-inner-2")

    def test_replace_seal_requires_open_bag(self):
        ledger = build_ledger(grants=[("g-outer", "alice", "outer", 2)])
        with self.assertRaises(OperationError):
            ledger.replace_seal("outer", "r1", "seal-o2")
        self.assertEqual(ledger.history(), [])

    def test_receipts_never_touch_grants_over_full_cycle(self):
        ledger = build_ledger(grants=[("g-outer", "alice", "outer", 2)])
        ledger.open_layer("outer", "alice", ["witness-a"])
        ledger.replace_seal("outer", "r1", "seal-o2")
        ledger.open_layer("outer", "alice", ["witness-b"])
        ledger.replace_seal("outer", "r2", "seal-o3")
        grant = ledger.snapshot()["grants"]["g-outer"]
        self.assertEqual(grant["used"], 2)
        self.assertEqual(grant["limit"], 2)
        self.assertEqual(grant["status"], "exhausted")
        # 第 3 次开封无剩余许可，尽管封条完好。
        with self.assertRaises(OperationError):
            ledger.open_layer("outer", "alice", ["witness-a"])


if __name__ == "__main__":
    unittest.main()
