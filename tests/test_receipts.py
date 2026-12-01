"""回执与消息流: 乱序到达、乱序最终一致、全确认耗用、重复回执。"""

import random
import unittest

from prepmats.exceptions import ReplayError
from prepmats.store import MaterialState

from tests._builders import (
    make_workbench,
    receipt_for,
    simple_graph,
)


class TestReceipts(unittest.TestCase):
    def test_full_flow_consumes_material(self):
        bench, stores = make_workbench(simple_graph())
        mid = bench.reserve("m1")
        bench.send("P1", "m1", b"m")
        bench.send("P2", "m1", b"m")
        bench.deliver_receipt(receipt_for("P1", "m1", mid, b"m", 1))
        # 只到一份回执: 仍为 LOCKED。
        for store in stores:
            self.assertEqual(store.state_of(mid), MaterialState.LOCKED)
        bench.deliver_receipt(receipt_for("P2", "m1", mid, b"m", 1))
        for store in stores:
            self.assertEqual(store.state_of(mid), MaterialState.CONSUMED)
        # 耗用后材料编号不会回到可用池。
        self.assertNotIn(mid, bench.allocator.eligible_materials())

    def test_receipts_arrive_in_reverse_order(self):
        bench, stores = make_workbench(simple_graph())
        mid = bench.reserve("m2")
        bench.send("P1", "m2", b"x")
        bench.send("P2", "m2", b"x")
        # 故意逆序投递。
        bench.deliver_receipt(receipt_for("P2", "m2", mid, b"x", 2))
        bench.deliver_receipt(receipt_for("P1", "m2", mid, b"x", 2))
        for store in stores:
            self.assertEqual(store.state_of(mid), MaterialState.CONSUMED)

    def test_shuffled_receipts_give_same_final_state(self):
        rng = random.Random(20261202)
        final_states = []
        for _ in range(5):
            bench, stores = make_workbench(simple_graph())
            plan = bench.reserve_plan()
            receipts = []
            for inst, mid in plan.items():
                round_no = bench._rounds[inst]
                for party in bench.parties:
                    bench.send(party, inst, b"payload")
                    receipts.append(
                        receipt_for(party, inst, mid, b"payload", round_no)
                    )
            rng.shuffle(receipts)
            for r in receipts:
                bench.deliver_receipt(r)
            snapshot = {
                p: [
                    (mid, store.state_of(mid).value)
                    for mid in store.held_ids()
                    if store.state_of(mid) != MaterialState.AVAILABLE
                ]
                for p, store in bench.allocator.stores.items()
            }
            final_states.append(snapshot)
        self.assertEqual(len({repr(s) for s in final_states}), 1)
        # 三个实例全部耗用。
        for store in bench.allocator.stores.values():
            self.assertEqual(
                sorted(store.ids_by_state(MaterialState.CONSUMED)), [1, 2, 3]
            )

    def test_duplicate_identical_receipt_is_idempotent(self):
        bench, _ = make_workbench(simple_graph())
        mid = bench.reserve("m1")
        bench.send("P1", "m1", b"m")
        bench.send("P2", "m1", b"m")
        r = receipt_for("P1", "m1", mid, b"m", 1)
        bench.deliver_receipt(r)
        bench.deliver_receipt(r)  # 完全重复, 幂等
        self.assertEqual(bench.receipts.count_for("m1"), 1)

    def test_conflicting_duplicate_receipt_rejected(self):
        bench, _ = make_workbench(simple_graph())
        mid = bench.reserve("m1")
        bench.send("P1", "m1", b"m")
        bench.send("P2", "m1", b"m")
        bench.deliver_receipt(receipt_for("P1", "m1", mid, b"m", 1))
        bad = receipt_for("P1", "m1", mid, b"different", 1)
        with self.assertRaises(ReplayError):
            bench.deliver_receipt(bad)

    def test_receipt_wrong_material_rejected(self):
        bench, _ = make_workbench(simple_graph())
        bench.reserve("m1")  # 绑定 1
        bench.send("P1", "m1", b"m")
        bad = receipt_for("P2", "m1", 9, b"m", 1)
        with self.assertRaises(ReplayError):
            bench.deliver_receipt(bad)

    def test_early_receipt_buffered_then_applied(self):
        bench, stores = make_workbench(simple_graph())
        # 预留之前回执先到。
        early = receipt_for("P1", "m1", 1, b"m", 1)
        bench.deliver_receipt(early)
        self.assertEqual(bench.receipts.count_for("m1"), 0)
        self.assertEqual(len(bench.receipts.pending), 1)
        bench.reserve("m1")  # 材料 1
        # 预留后自动补处理, 且首个信号即锁定。
        self.assertEqual(bench.receipts.count_for("m1"), 1)
        for store in stores:
            self.assertEqual(store.state_of(1), MaterialState.LOCKED)


if __name__ == "__main__":
    unittest.main()
