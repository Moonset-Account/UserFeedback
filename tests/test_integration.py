"""端到端集成测试：交错插入、撤回、重映射与多层折叠。

数据完全本地合成，并通过测试内独立实现的全枚举回放器交叉验证每组
净值端点与轨迹赋值。
"""

import unittest

from reverse_accounting import (
    Bucket,
    LayerSpec,
    MappingSnapshot,
    Record,
    reverse_replay,
)

from tests.test_aggregation import brute_replay


class EndToEndTest(unittest.TestCase):
    def test_interleaved_replay(self):
        buckets = [
            Bucket(0, 10),
            Bucket(10, 20),
            Bucket(20, 30),
            Bucket(30, 40),
        ]
        snapshots = [
            MappingSnapshot(0, {"k1": "A", "k2": "B"}),
            MappingSnapshot(12, {"k1": "B", "k2": "A"}),
            MappingSnapshot(25, {"k1": "A", "k2": "A"}),
        ]
        records = [
            Record("u1", 3, "k1", domain=(1, 4)),       # A b0
            Record("u2", 11, "k2", domain=(0, 5)),      # 12 前 -> B b1
            Record("k1", 15, "k1", value=3),            # 12 后 -> B b1
            Record("k2", 22, "k2", value=2),            # A b2（12 映射）
            Record("undo1", 27, "k1", retracts="u1"),   # 沿 u1 -> A b2
            Record("k3", 28, "k1", value=5),            # 25 映射后 -> A b2
            Record("u3", 33, "k2", domain=(2, 6)),      # 25 后 -> A b3
            Record("undo2", 36, "k2", retracts="u2"),   # 沿 u2 -> B b3
        ]
        # 真实路由（已由 _route 打印核实）：
        #   A: u1(b0)、k2=2(b2)、undo1=-u1(b2)、k3=5(b2)、u3(b3)
        #   B: u2(b1)、k1=3(b1)、undo2=-u2(b3)
        layers = [
            LayerSpec("hourly", {
                # B b1 = u2 + 3
                ("B", 10, 20): 6,        # => u2 = 3
                # A b2 = 2 - u1 + 5 = 7 - u1
                ("A", 20, 30): 4,        # => u1 = 3
            }),
            LayerSpec("rolled", {
                # 折叠不等长区间 [10,30)：
                # B b1: u2 + 3；A b2: 7 - u1
                ("B", 10, 30): 6,        # u2 = 3
                ("A", 10, 30): 4,        # 7 - u1 = 4
                # 整段 [0,40)：
                # A: u1 + (7 - u1) + u3 = 7 + u3
                ("A", 0, 40): 12,        # => u3 = 5
                # B: (u2 + 3) - u2 = 3（u2 插入与撤回抵消）
                ("B", 0, 40): 3,
            }),
        ]
        sol = reverse_replay(buckets, snapshots, records, layers, (0, 40))
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.witness, {"u1": 3, "u2": 3, "u3": 5})

        feasible, nets = brute_replay(
            buckets, snapshots, records, layers, (0, 40)
        )
        self.assertTrue(feasible)
        self.assertEqual(len(feasible), 1)  # 三个未知都被锁死
        for group, result in sol.groups.items():
            vals = nets[group]
            self.assertEqual(result.min_net, min(vals))
            self.assertEqual(result.max_net, max(vals))
            for traj in (result.min_trajectory, result.max_trajectory):
                self.assertEqual(
                    sum(e.signed_value for e in traj.events), traj.net
                )
                self.assertIn(traj.assignment, feasible)
        # 撤回配对跨组存在：汇总端点轨迹的全部事件再核对。
        all_events = {}
        for result in sol.groups.values():
            for ev in result.min_trajectory.events:
                all_events[ev.record_id] = ev
        self.assertEqual(
            all_events["undo1"].group, all_events["u1"].group
        )
        self.assertEqual(
            all_events["undo1"].signed_value,
            -all_events["u1"].signed_value,
        )
        self.assertEqual(
            all_events["undo2"].group, all_events["u2"].group
        )
        self.assertEqual(
            all_events["undo2"].signed_value,
            -all_events["u2"].signed_value,
        )
        # 所有记录都应在某组轨迹中出现一次。
        self.assertEqual(
            set(all_events), {r.record_id for r in records}
        )

    def test_all_known_records_have_no_unknowns(self):
        buckets = [Bucket(0, 10), Bucket(10, 20)]
        snapshots = [MappingSnapshot(0, {"k": "G"})]
        records = [
            Record("a", 2, "k", value=5),
            Record("b", 6, "k", value=-2),
            Record("c", 12, "k", retracts="a"),
        ]
        layers = [LayerSpec("p", {("G", 0, 20): -2})]  # 5 - 2 - 5
        sol = reverse_replay(buckets, snapshots, records, layers, (0, 20))
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.unknown_ids, ())
        g = sol.groups["G"]
        self.assertEqual((g.min_net, g.max_net), (-2, -2))
        self.assertEqual(g.min_trajectory.assignment, {})

    def test_negative_values_and_negative_net(self):
        buckets = [Bucket(0, 10)]
        snapshots = [MappingSnapshot(0, {"k": "G"})]
        records = [
            Record("u", 3, "k", domain=(-5, -1)),
            Record("c", 4, "k", value=-4),
        ]
        layers = [LayerSpec("p", {})]
        sol = reverse_replay(buckets, snapshots, records, layers, (0, 10))
        self.assertTrue(sol.feasible)
        g = sol.groups["G"]
        # u ∈ [-5,-1]，加上常数 -4 => 净值 [-9, -5]
        self.assertEqual((g.min_net, g.max_net), (-9, -5))
        self.assertEqual(
            g.min_trajectory.assignment["u"], -5
        )
        self.assertEqual(
            g.max_trajectory.assignment["u"], -1
        )


if __name__ == "__main__":
    unittest.main()
