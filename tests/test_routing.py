"""路由、撤回与键重映射语义测试。

关键规则（题面）：
- 撤回沿原事件的路由；
- 较晚的键重映射不改变既有输入所属；
- 每个事件取值在有限整数区间。
"""

import unittest

from reverse_accounting import (
    Bucket,
    LayerSpec,
    MappingSnapshot,
    Record,
    reverse_replay,
)
from reverse_accounting.engine import ReverseAccountingError


BUCKETS = [Bucket(0, 10), Bucket(10, 20), Bucket(20, 30), Bucket(30, 40)]


class RoutingTest(unittest.TestCase):
    def setUp(self):
        # t=15 起 k1 从 A 重映射到 B；k2 始终在 B。
        self.snapshots = [
            MappingSnapshot(0, {"k1": "A", "k2": "B"}),
            MappingSnapshot(15, {"k1": "B", "k2": "B"}),
        ]

    def test_remap_only_affects_later_events(self):
        records = [
            Record("old", 5, "k1", value=4),    # 重映射前 -> A
            Record("new", 18, "k1", value=2),   # 重映射后 -> B
        ]
        # 用聚合约束锁定两个组各自的净值。
        layers = [
            LayerSpec("p", {
                ("A", 0, 10): 4,
                ("B", 10, 20): 2,
            })
        ]
        sol = reverse_replay(BUCKETS, self.snapshots, records, layers, (0, 20))
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.groups["A"].min_net, 4)
        self.assertEqual(sol.groups["B"].min_net, 2)

    def test_retraction_follows_original_route_after_remap(self):
        records = [
            Record("e1", 5, "k1", value=6),          # 旧路由 -> A
            Record("e2", 12, "k2", value=3),         # B
            Record("undo", 25, "k1", retracts="e1"), # t=25 已重映射，
                                                      # 但撤回必须仍走 A
        ]
        layers = [
            LayerSpec("p", {
                ("A", 0, 30): 0,   # +6 - 6
                ("B", 0, 30): 3,
            })
        ]
        sol = reverse_replay(BUCKETS, self.snapshots, records, layers, (0, 30))
        self.assertTrue(sol.feasible)
        a = sol.groups["A"]
        self.assertEqual((a.min_net, a.max_net), (0, 0))
        kinds = {ev.record_id: (ev.group, ev.signed_value, ev.kind)
                 for ev in a.min_trajectory.events}
        self.assertEqual(kinds["e1"], ("A", 6, "insert"))
        self.assertEqual(kinds["undo"], ("A", -6, "retraction"))
        # B 组轨迹里绝不能出现撤回。
        b_events = {ev.record_id for ev in sol.groups["B"].min_trajectory.events}
        self.assertNotIn("undo", b_events)

    def test_retraction_of_unknown_keeps_single_shared_value(self):
        records = [
            Record("u", 5, "k1", domain=(1, 4)),
            Record("undo", 25, "k1", retracts="u"),
        ]
        layers = [
            LayerSpec("p", {
                ("A", 0, 10): 0,   # 区间不含撤回，A 在该区间净值为未知 x，
                                   # 因此不给出常量约束；改用目标区间整体。
            })
        ]
        # 整体 [0,30)：+x - x = 0，与 x 取值无关。
        layers = [LayerSpec("p", {("A", 0, 30): 0})]
        sol = reverse_replay(BUCKETS, self.snapshots, records, layers, (0, 30))
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.unknown_ids, ("u",))
        a = sol.groups["A"]
        self.assertEqual((a.min_net, a.max_net), (0, 0))
        assign = a.min_trajectory.assignment
        signed = {ev.record_id: ev.signed_value
                  for ev in a.min_trajectory.events}
        self.assertEqual(signed["u"], assign["u"])
        self.assertEqual(signed["undo"], -assign["u"])

    def test_timestamp_before_first_snapshot_rejected(self):
        records = [Record("x", -1, "k1", value=1)]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )

    def test_unknown_key_rejected(self):
        records = [Record("x", 5, "ghost", value=1)]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )


class RetractionValidationTest(unittest.TestCase):
    def setUp(self):
        self.snapshots = [MappingSnapshot(0, {"k": "G"})]

    def test_retraction_must_reference_existing_record(self):
        records = [Record("r", 5, "k", retracts="missing")]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )

    def test_retraction_cannot_reference_retraction(self):
        records = [
            Record("a", 2, "k", value=1),
            Record("b", 4, "k", retracts="a"),
            Record("c", 6, "k", retracts="b"),
        ]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )

    def test_retraction_cannot_carry_its_own_value(self):
        records = [
            Record("a", 2, "k", value=1),
            Record("b", 4, "k", value=9, retracts="a"),
        ]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )

    def test_forward_reference_rejected(self):
        records = [
            Record("b", 4, "k", retracts="a"),
            Record("a", 6, "k", value=1),
        ]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )

    def test_duplicate_record_id_rejected(self):
        records = [
            Record("a", 2, "k", value=1),
            Record("a", 4, "k", value=2),
        ]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )

    def test_more_than_twelve_unknowns_rejected(self):
        records = [
            Record(f"u{i}", i, "k", domain=(0, 1))
            for i in range(13)
        ]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 40),
            )

    def test_exactly_twelve_unknowns_accepted(self):
        records = [
            Record(f"u{i}", i % 4 * 10 + 1, "k", domain=(0, 1))
            for i in range(12)
        ]
        sol = reverse_replay(
            BUCKETS, self.snapshots, records,
            [LayerSpec("p", {})], (0, 40),
        )
        self.assertTrue(sol.feasible)
        self.assertEqual(len(sol.unknown_ids), 12)


    def test_multiple_retractions_share_one_insert_value(self):
        records = [
            Record("u", 2, "k", domain=(1, 5)),
            Record("d1", 12, "k", retracts="u"),
            Record("d2", 22, "k", retracts="u"),
        ]
        sol = reverse_replay(
            BUCKETS, self.snapshots, records,
            [LayerSpec("p", {})], (0, 30),
        )
        self.assertTrue(sol.feasible)
        g = sol.groups["G"]
        # 净值 = u - u - u = -u，u∈[1,5] => [-5,-1]
        self.assertEqual((g.min_net, g.max_net), (-5, -1))
        signed = {
            ev.record_id: ev.signed_value
            for ev in g.min_trajectory.events
        }
        self.assertEqual(signed["d1"], -signed["u"])
        self.assertEqual(signed["d2"], -signed["u"])


class InputShapeTest(unittest.TestCase):
    def setUp(self):
        self.snapshots = [MappingSnapshot(0, {"k": "G"})]

    def test_empty_records_is_feasible_with_empty_groups(self):
        sol = reverse_replay(
            BUCKETS, self.snapshots, [],
            [LayerSpec("p", {})], (0, 20),
        )
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.groups, {})
        self.assertEqual(sol.unknown_ids, ())

    def test_no_layers_is_feasible(self):
        records = [Record("a", 2, "k", value=1)]
        sol = reverse_replay(
            BUCKETS, self.snapshots, records, [], (0, 10),
        )
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.groups["G"].min_net, 1)

    def test_duplicate_layer_name_rejected(self):
        records = [Record("a", 2, "k", value=1)]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("same", {}), LayerSpec("same", {})],
                (0, 10),
            )

    def test_record_with_neither_value_nor_domain_rejected(self):
        records = [Record("a", 2, "k")]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )

    def test_record_with_both_value_and_domain_rejected(self):
        records = [Record("a", 2, "k", value=1, domain=(0, 2))]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )


if __name__ == "__main__":
    unittest.main()
