"""两方在分支交汇前后分别重启的轨迹核对 (题目核心场景)。

图::

    m0
    └─ PublicBranch(选 left): m1 (m1x 剪枝)
       └─ PrivateSelect: m2(左) / m3(右)
          └─ join
             └─ m4

活跃实例: m0, m1, m2, m3, m4, 分别绑定材料 1..5。
"""

import unittest

from prepmats.engine import PartyAgent, Workbench
from prepmats.exceptions import ReplayError, RevocationError
from prepmats.store import MaterialState

from tests._builders import (
    branch_join_graph,
    make_stores,
    make_workbench,
    receipt_for,
)


def snapshot(bench: Workbench):
    """可比较的两方台账快照。"""
    out = {}
    for party in bench.parties:
        store = bench.allocator.stores[party]
        out[party] = {
            "available": store.ids_by_state(MaterialState.AVAILABLE),
            "reserved": store.ids_by_state(MaterialState.RESERVED),
            "locked": store.ids_by_state(MaterialState.LOCKED),
            "consumed": store.ids_by_state(MaterialState.CONSUMED),
            "bindings": dict(store.bindings),
        }
    return out


class TestRestartTrajectory(unittest.TestCase):
    def setUp(self):
        self.graph = branch_join_graph()
        self.active_ids = [m.instance_id for m in self.graph.active_instances()]
        self.assertEqual(self.active_ids, ["m0", "m1", "m2", "m3", "m4"])
        self.bench, _ = make_workbench(self.graph)
        self.plan = self.bench.reserve_plan()
        self.assertEqual(self.plan, {
            "m0": 1, "m1": 2, "m2": 3, "m3": 4, "m4": 5,
        })

    def _send_both(self, inst, payload):
        for party in self.bench.parties:
            self.bench.send(party, inst, payload)

    def _confirm_both(self, inst, payload):
        mid = self.plan[inst]
        round_no = self.bench._rounds[inst]
        for party in self.bench.parties:
            self.bench.deliver_receipt(
                receipt_for(party, inst, mid, payload, round_no)
            )

    def test_p1_restart_before_join_p2_restart_after_join(self):
        bench = self.bench
        # ---- 交汇前: m0、m1 完整跑完 (预留->发送->全回执->耗用) ----
        self._send_both("m0", b"p-m0")
        self._confirm_both("m0", b"p-m0")
        self._send_both("m1", b"p-m1")
        self._confirm_both("m1", b"p-m1")

        # ---- 交汇点前的中间态: m2 两方已发送 (锁定, 回执未齐) ----
        self._send_both("m2", b"p-m2")
        for store in bench.allocator.stores.values():
            self.assertEqual(store.state_of(3), MaterialState.LOCKED)

        # 里程碑 A: P1 在交汇前掉电重启。
        agent_p1 = PartyAgent(bench, "P1")
        agent_p1.crash()
        # 易失缓存清空, 持久发送日志仍在。
        self.assertEqual(agent_p1._session_cache, {})
        agent_p1 = PartyAgent.recover(bench, "P1")
        self.assertTrue(agent_p1.journal().has_sent("m2"))
        # 重发原消息 (同实例/同材料/同载荷) 必须成功且幂等。
        agent_p1.send("m2", b"p-m2")
        # 改载荷重放必须被拦截。
        with self.assertRaises(ReplayError):
            agent_p1.send("m2", b"p-m2-tampered")
        # 锁定材料不可撤销。
        with self.assertRaises(RevocationError):
            bench.revoke("m2")

        # 补齐 m2 回执 -> 耗用; 随后 m3 完整跑完, 越过交汇点。
        self._confirm_both("m2", b"p-m2")
        self._send_both("m3", b"p-m3")
        self._confirm_both("m3", b"p-m3")

        state_at_join = snapshot(bench)
        # m0,m1,m2,m3 已耗; m4 仅预留。
        for party in bench.parties:
            self.assertEqual(
                state_at_join[party]["consumed"], [1, 2, 3, 4]
            )
            self.assertEqual(state_at_join[party]["reserved"], [5])

        # 里程碑 B: P2 在交汇后掉电, 从事件日志在全新进程重建。
        durable = bench.to_durable()
        fresh_stores = make_stores()
        bench2 = Workbench.from_durable(durable, self.graph, fresh_stores)
        agent_p2 = PartyAgent.recover(bench2, "P2")
        # 重建结果与重启前逐方一致。
        self.assertEqual(snapshot(bench2), state_at_join)
        # P2 的历史发送记录完整保留。
        for inst in ("m0", "m1", "m2", "m3"):
            self.assertTrue(agent_p2.journal().has_sent(inst))

        # 交汇后的 m4: 预留仍在, 两方继续完成。
        self.assertEqual(bench2.allocator.material_for("m4"), 5)
        for party in bench2.parties:
            bench2.send(party, "m4", b"p-m4")
        self._confirm_both_on(bench2, "m4", b"p-m4")
        for store in bench2.allocator.stores.values():
            self.assertEqual(store.state_of(5), MaterialState.CONSUMED)
        earliest = bench2.earliest("P1")
        self.assertEqual(earliest.stage, "done")

    def _confirm_both_on(self, bench: Workbench, inst, payload):
        mid = bench.allocator.material_for(inst)
        round_no = bench._rounds[inst]
        for party in bench.parties:
            bench.deliver_receipt(
                receipt_for(party, inst, mid, payload, round_no)
            )

    def test_two_independent_rebuilds_converge(self):
        bench = self.bench
        # 制造交错: m0 完成, m1 只发 P1, m2 两方已发无回执。
        self._send_both("m0", b"p-m0")
        self._confirm_both("m0", b"p-m0")
        bench.send("P1", "m1", b"p-m1")
        self._send_both("m2", b"p-m2")

        durable = bench.to_durable()
        rebuild_a = Workbench.from_durable(
            durable, self.graph, make_stores()
        )
        rebuild_b = Workbench.from_durable(
            durable, self.graph, make_stores()
        )
        # 两次独立重启重建出完全相同的两方台账。
        self.assertEqual(snapshot(rebuild_a), snapshot(rebuild_b))
        self.assertEqual(snapshot(rebuild_a), snapshot(bench))

        # 两个重建实例各自继续, 最终都能走到全部耗用。
        for rb in (rebuild_a, rebuild_b):
            rb.send("P2", "m1", b"p-m1")  # P2 补发
            self._confirm_both_on(rb, "m1", b"p-m1")
            self._confirm_both_on(rb, "m2", b"p-m2")
            self._send_both_on(rb, "m3", b"p-m3")
            self._confirm_both_on(rb, "m3", b"p-m3")
            self._send_both_on(rb, "m4", b"p-m4")
            self._confirm_both_on(rb, "m4", b"p-m4")
            for store in rb.allocator.stores.values():
                self.assertEqual(
                    store.ids_by_state(MaterialState.CONSUMED),
                    [1, 2, 3, 4, 5],
                )

    def _send_both_on(self, bench: Workbench, inst, payload):
        for party in bench.parties:
            bench.send(party, inst, payload)

    def test_restart_keeps_material_identity_across_instances(self):
        # 重启后尝试让新实例重用旧材料必须被拦住。
        bench = self.bench
        bench.send("P1", "m1", b"p-m1")  # 材料 2 锁定
        durable = bench.to_durable()
        restored = Workbench.from_durable(
            durable, self.graph, make_stores()
        )
        with self.assertRaises(ReplayError):
            restored.allocator.bind("m2", 2)
        # 已绑定实例的材料编号在恢复后保持不变。
        self.assertEqual(restored.allocator.material_for("m1"), 2)


if __name__ == "__main__":
    unittest.main()
