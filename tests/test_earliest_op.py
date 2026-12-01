"""每方最早能继续的运算: 阶段推进与两方视角差异。"""

import unittest

from tests._builders import (
    make_workbench,
    receipt_for,
    simple_graph,
)


class TestEarliestOp(unittest.TestCase):
    def test_earliest_before_any_reservation(self):
        bench, _ = make_workbench(simple_graph())
        for party in bench.parties:
            op = bench.earliest(party)
            self.assertEqual(op.instance_id, "m1")
            self.assertIsNone(op.material_id)
            self.assertEqual(op.stage, "awaiting_material")

    def test_earliest_after_reservation_is_ready_to_send(self):
        bench, _ = make_workbench(simple_graph())
        bench.reserve("m1")
        for party in bench.parties:
            op = bench.earliest(party)
            self.assertEqual(op.instance_id, "m1")
            self.assertEqual(op.material_id, 1)
            self.assertEqual(op.stage, "ready_to_send")

    def test_earliest_advances_after_consumption(self):
        bench, _ = make_workbench(simple_graph())
        mid = bench.reserve("m1")
        bench.send("P1", "m1", b"m")
        op = bench.earliest("P1")
        self.assertEqual(op.stage, "awaiting_confirmations")
        bench.send("P2", "m1", b"m")
        bench.deliver_receipt(receipt_for("P1", "m1", mid, b"m", 1))
        bench.deliver_receipt(receipt_for("P2", "m1", mid, b"m", 1))
        op = bench.earliest("P1")
        self.assertEqual(op.instance_id, "m2")
        self.assertEqual(op.stage, "awaiting_material")

    def test_earliest_done_when_all_consumed(self):
        bench, _ = make_workbench(simple_graph())
        for inst in ("m1", "m2", "m3"):
            mid = bench.reserve(inst)
            round_no = bench._rounds[inst]
            for party in bench.parties:
                bench.send(party, inst, b"m")
            for party in bench.parties:
                bench.deliver_receipt(
                    receipt_for(party, inst, mid, b"m", round_no)
                )
        op = bench.earliest("P2")
        self.assertEqual(op.stage, "done")
        self.assertIsNone(op.instance_id)

    def test_earliest_skips_consumed_and_reports_reserved_next(self):
        bench, _ = make_workbench(simple_graph())
        # m1 完整耗用, m2 已预留未发送。
        mid1 = bench.reserve("m1")
        for party in bench.parties:
            bench.send(party, "m1", b"m")
        for party in bench.parties:
            bench.deliver_receipt(
                receipt_for(party, "m1", mid1, b"m", 1)
            )
        bench.reserve("m2")
        op = bench.earliest("P1")
        self.assertEqual(op.instance_id, "m2")
        self.assertEqual(op.material_id, 2)
        self.assertEqual(op.stage, "ready_to_send")


if __name__ == "__main__":
    unittest.main()
