"""锁定与撤销: 任一发送即全局锁定、全未确认才可撤销、锁定后拒绝改派。"""

import unittest

from prepmats.exceptions import ReplayError, RevocationError, UnknownInstanceError
from prepmats.store import MaterialState

from tests._builders import (
    make_workbench,
    receipt_for,
    simple_graph,
)


class TestLockAndRevoke(unittest.TestCase):
    def setUp(self):
        self.bench, self.stores = make_workbench(simple_graph())
        self.bench.reserve("m1")  # 材料 1

    def test_revoke_allowed_when_nobody_sent(self):
        mid = self.bench.revoke("m1")
        self.assertEqual(mid, 1)
        for store in self.stores:
            self.assertEqual(store.state_of(1), MaterialState.AVAILABLE)
            self.assertNotIn(1, store.bindings)
        # 撤销后材料可重新分配给同一实例。
        self.assertEqual(self.bench.reserve("m1"), 1)

    def test_send_locks_material_at_all_parties(self):
        self.bench.send("P1", "m1", b"round-1-msg")
        for store in self.stores:
            self.assertEqual(store.state_of(1), MaterialState.LOCKED)
            self.assertEqual(store.bindings[1], "m1")

    def test_revoke_blocked_after_one_party_sends(self):
        self.bench.send("P1", "m1", b"round-1-msg")
        with self.assertRaises(RevocationError):
            self.bench.revoke("m1")
        # P2 也不能改派: 材料保持锁定。
        self.assertEqual(
            self.stores[1].state_of(1), MaterialState.LOCKED
        )

    def test_revoke_blocked_by_receipt_without_local_send(self):
        # 极端交错: 本方没发, 但对方的回执先到了 => 同样不能撤销。
        r = receipt_for("P2", "m1", 1, b"round-1-msg", 1)
        self.bench.deliver_receipt(r)
        with self.assertRaises(RevocationError):
            self.bench.revoke("m1")

    def test_rebind_after_lock_rejected(self):
        self.bench.send("P1", "m1", b"round-1-msg")
        with self.assertRaises(ReplayError):
            self.bench.allocator.bind("m2", 1)

    def test_revoke_unknown_instance(self):
        with self.assertRaises(UnknownInstanceError):
            self.bench.revoke("m-not-exist")

    def test_pending_receipt_blocks_revoke(self):
        # 回执先于预留到达, 再预留后立刻锁定, 撤销必须被拦住。
        bench, _ = make_workbench(simple_graph())
        early = receipt_for("P1", "m2", 5, b"early", 2)
        bench.deliver_receipt(early)  # 进入 pending
        bench.reserve("m2", material_id=5)
        self.assertEqual(
            bench.allocator.stores["P1"].state_of(5), MaterialState.LOCKED
        )
        with self.assertRaises(RevocationError):
            bench.revoke("m2")

    def test_revoke_then_reassign_uses_freed_material(self):
        bench, _ = make_workbench(simple_graph())
        bench.reserve("m1")  # 1
        bench.reserve("m2")  # 2
        bench.revoke("m1")
        # 新实例的自动分配应当能复用被释放的最小编号 1。
        self.assertEqual(bench.reserve("m3"), 1)
        # m2 仍持有 2。
        self.assertEqual(bench.allocator.material_for("m2"), 2)


if __name__ == "__main__":
    unittest.main()
