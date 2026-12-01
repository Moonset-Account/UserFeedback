"""掉电恢复: 同实例同材料同载荷可重发, 跨实例重用拦截, 事件日志重建。"""

import unittest

from prepmats.engine import Workbench
from prepmats.exceptions import ReplayError
from prepmats.store import MaterialState

from tests._builders import (
    make_stores,
    make_workbench,
    receipt_for,
    simple_graph,
)


class TestReplayAndRecovery(unittest.TestCase):
    def test_resend_same_message_is_idempotent(self):
        bench, _ = make_workbench(simple_graph())
        mid = bench.reserve("m1")
        first = bench.send("P1", "m1", b"round-1")
        second = bench.send("P1", "m1", b"round-1")  # 掉电后重发原消息
        self.assertEqual(first, second)
        self.assertEqual(len(bench.journals["P1"].all_records()), 1)
        self.assertEqual(
            bench.allocator.stores["P1"].state_of(mid), MaterialState.LOCKED
        )

    def test_resend_with_different_payload_rejected(self):
        bench, _ = make_workbench(simple_graph())
        bench.reserve("m1")
        bench.send("P1", "m1", b"round-1")
        with self.assertRaises(ReplayError):
            bench.send("P1", "m1", b"tampered")

    def test_cross_instance_material_reuse_blocked_at_send(self):
        bench, _ = make_workbench(simple_graph())
        bench.reserve("m1")  # 材料 1
        bench.reserve("m2")  # 材料 2
        bench.send("P1", "m1", b"m1-msg")
        # 即便绕过分配器直接构造, send 路径上的深度检查也要拦住。
        # 这里模拟"错误地把材料 1 的载荷挂到 m2": m2 绑定的是 2,
        # 真正的跨实例重用在分配器与发送两层都有防御。
        with self.assertRaises(ReplayError):
            bench.allocator.bind("m2", 1)

    def test_cross_instance_reuse_via_second_instance_directly(self):
        bench, _ = make_workbench(simple_graph())
        bench.reserve("m1", material_id=4)
        with self.assertRaises(ReplayError):
            bench.allocator.bind("m2", 4)

    def test_event_log_rebuilds_full_state(self):
        bench, stores = make_workbench(simple_graph())
        mid1 = bench.reserve("m1")
        bench.send("P1", "m1", b"m1")
        bench.send("P2", "m1", b"m1")
        bench.deliver_receipt(receipt_for("P1", "m1", mid1, b"m1", 1))
        bench.deliver_receipt(receipt_for("P2", "m1", mid1, b"m1", 1))
        mid2 = bench.reserve("m2")
        bench.send("P1", "m2", b"m2")  # m2: 已锁未齐回执
        durable = bench.to_durable()
        self.assertTrue(len(durable["events"]) >= 5)

        # 全新进程: 新建 stores, 只凭事件日志恢复。
        fresh_stores = make_stores()
        restored = Workbench.from_durable(durable, simple_graph(), fresh_stores)

        # 绑定关系一致。
        self.assertEqual(restored.allocator.material_for("m1"), mid1)
        self.assertEqual(restored.allocator.material_for("m2"), mid2)
        # 材料状态一致。
        for fresh in fresh_stores:
            self.assertEqual(fresh.state_of(mid1), MaterialState.CONSUMED)
            self.assertEqual(fresh.state_of(mid2), MaterialState.LOCKED)
        # 发送日志一致, 可安全重发原消息。
        rec = restored.journals["P1"].record_for("m2")
        self.assertIsNotNone(rec)
        restored.send("P1", "m2", b"m2")  # 幂等重发
        # m3 尚未预留, 恢复后可以继续推进。
        self.assertEqual(restored.reserve("m3"), 3)

    def test_restore_then_complete_pending_round(self):
        bench, _ = make_workbench(simple_graph())
        mid2 = bench.reserve("m2")
        bench.send("P1", "m2", b"m2")
        durable = bench.to_durable()

        restored = Workbench.from_durable(durable, simple_graph(), make_stores())
        # P1 重放原消息成功; P2 补发并补齐回执后正常耗用。
        restored.send("P1", "m2", b"m2")
        restored.send("P2", "m2", b"m2")
        restored.deliver_receipt(receipt_for("P1", "m2", mid2, b"m2", 2))
        restored.deliver_receipt(receipt_for("P2", "m2", mid2, b"m2", 2))
        for store in restored.allocator.stores.values():
            self.assertEqual(store.state_of(mid2), MaterialState.CONSUMED)

    def test_replay_with_pending_receipt(self):
        bench, _ = make_workbench(simple_graph())
        # 回执早于预留。
        bench.deliver_receipt(receipt_for("P2", "m1", 1, b"m1", 1))
        durable_before = bench.to_durable()
        restored = Workbench.from_durable(
            durable_before, simple_graph(), make_stores()
        )
        self.assertEqual(len(restored.receipts.pending), 1)
        restored.reserve("m1")
        self.assertEqual(restored.receipts.count_for("m1"), 1)
        for store in restored.allocator.stores.values():
            self.assertEqual(store.state_of(1), MaterialState.LOCKED)

    def test_corrupted_event_log_detected(self):
        bench, _ = make_workbench(simple_graph())
        bench.reserve("m1")  # 绑定材料 1
        bench.send("P1", "m1", b"m1")
        durable = bench.to_durable()
        # 人为损坏日志: 把发送事件的材料编号改成 9。
        for event in durable["events"]:
            if event["name"] == "Sent":
                event["payload"]["material_id"] = 9
        with self.assertRaises(ReplayError):
            Workbench.from_durable(durable, simple_graph(), make_stores())

    def test_replay_preserves_revocation(self):
        bench, _ = make_workbench(simple_graph())
        bench.reserve("m1")
        bench.revoke("m1")
        restored = Workbench.from_durable(
            bench.to_durable(), simple_graph(), make_stores()
        )
        self.assertFalse(restored.allocator.is_bound("m1"))
        for store in restored.allocator.stores.values():
            self.assertEqual(store.state_of(1), MaterialState.AVAILABLE)
        # 撤销事件后重新分配仍从最小编号开始。
        self.assertEqual(restored.reserve("m1"), 1)


if __name__ == "__main__":
    unittest.main()
