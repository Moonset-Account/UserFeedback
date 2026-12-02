"""超步间重新分片：从屏障快照续算，结果与不迁移一致。"""

import unittest

from batchsp import (
    Edge,
    Engine,
    Graph,
    PartitionMap,
    ScriptedArrivalPolicy,
    classify,
    solve,
)
from helpers import assert_matches_reference, assert_solution_valid


def mixed_graph():
    return Graph(
        list(range(8)),
        [
            Edge("a", 0, 1, 3),
            Edge("b", 0, 2, -2),
            Edge("c", 1, 3, 2),
            Edge("d", 2, 3, 4),
            Edge("e", 3, 4, -1),
            Edge("f", 4, 2, -2),   # 2->3->4->2 环：4 + (-1) + (-2) = 1 >0？
            Edge("g", 4, 5, 1),
            Edge("h", 5, 4, -5),   # 4->5->4 环：1-5 = -4（负环）
            Edge("i", 0, 6, 10),
            Edge("j", 7, 6, 1),    # 7 不可达
        ],
    )


class TestResharding(unittest.TestCase):
    def setUp(self):
        self.graph = mixed_graph()
        self.pm1 = PartitionMap.balanced(self.graph.vertices, 1)
        self.pm2 = PartitionMap.balanced(self.graph.vertices, 3)
        self.pm3 = PartitionMap({v: ("X" if v % 2 == 0 else "Y") for v in self.graph.vertices})

    def _baseline(self):
        return solve(self.graph, self.pm1, 0)

    def test_migrate_every_superstep(self):
        layouts = [self.pm1, self.pm2, self.pm3]
        eng = Engine(self.graph, self.pm1, 0)
        step = 0
        while not eng.idle and eng.superstep < len(self.graph) + 1:
            eng.step()
            if not eng.idle and eng.superstep < len(self.graph) + 1:
                eng = eng.reshard(layouts[step % len(layouts)])
            step += 1
        migrated = classify(eng)
        baseline = self._baseline()
        assert_solution_valid(self.graph, 0, migrated)
        self.assertEqual(migrated.kinds(), baseline.kinds())
        self.assertEqual(migrated.finite_distances(), baseline.finite_distances())
        assert_matches_reference(self.graph, 0, migrated)

    def test_restore_from_manual_snapshot(self):
        # 跑到超步 3 后导出快照，用新分片恢复后续算。
        eng = Engine(self.graph, self.pm2, 0)
        for _ in range(3):
            eng.step()
        snap = eng.snapshot()
        self.assertEqual(snap.superstep, 3)

        restored = Engine.from_snapshot(self.graph, snap, partitions=self.pm3)
        restored.run()
        sol = classify(restored)

        baseline = self._baseline()
        self.assertEqual(sol.kinds(), baseline.kinds())
        self.assertEqual(sol.finite_distances(), baseline.finite_distances())
        # 历史轨迹在快照中保留，续算后轮次连续。
        self.assertEqual(restored.history[0]["superstep"], 0)
        self.assertEqual(restored.superstep, baseline.snapshot.superstep)

    def test_pending_messages_follow_vertex_not_partition(self):
        eng = Engine(self.graph, self.pm1, 0)
        eng.step()
        snap = eng.snapshot()
        recipients_before = sorted(m.recipient for m in snap.pending)
        restored = Engine.from_snapshot(self.graph, snap, partitions=self.pm3)
        recipients_after = sorted(m.recipient for m in restored.pending)
        self.assertEqual(recipients_after, recipients_before)
        # 续跑一轮后消息确实被新分片的顶点消费。
        record = restored.step()
        touched = {v for v, _ in record["delivered"]}
        self.assertTrue(touched)
        for v in touched:
            self.assertEqual(
                restored.partitions.partition_of(v),
                self.pm3.partition_of(v),
            )

    def test_reshard_preserves_duplicate_delivery_semantics(self):
        pol = ScriptedArrivalPolicy(
            duplicates=lambda r, s, v: 2 if s % 2 == 0 else 0
        )
        eng = Engine(self.graph, self.pm2, 0, pol)
        while not eng.idle and eng.superstep < len(self.graph) + 1:
            eng.step()
            if not eng.idle:
                eng = eng.reshard(
                    self.pm3 if eng.superstep % 2 else self.pm1
                )
        sol = classify(eng)
        baseline = self._baseline()
        self.assertEqual(sol.kinds(), baseline.kinds())
        self.assertEqual(sol.finite_distances(), baseline.finite_distances())
        assert_matches_reference(self.graph, 0, sol)

    def test_snapshot_roundtrip_is_state_equal(self):
        eng = Engine(self.graph, self.pm2, 0)
        for _ in range(2):
            eng.step()
        snap = eng.snapshot()
        twin = Engine.from_snapshot(self.graph, snap)
        self.assertEqual(twin.superstep, eng.superstep)
        self.assertEqual(twin.distances, eng.distances)
        self.assertEqual(twin.pred_edge, eng.pred_edge)
        self.assertEqual(
            [m for m in twin.pending], [m for m in eng.pending]
        )
        self.assertEqual(twin.partitions.as_dict(), eng.partitions.as_dict())

    def test_classify_requires_enough_supersteps(self):
        eng = Engine(self.graph, self.pm1, 0)
        eng.step()
        with self.assertRaises(RuntimeError):
            classify(eng)


if __name__ == "__main__":
    unittest.main()
