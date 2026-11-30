"""聚合折叠、多层共享取值与净值端点测试。

测试内置一个独立的"暴力回放器"：枚举所有未知值的笛卡尔积，按路由
规则独立重放每层聚合与目标区间净值，再与模块输出逐一核对，保证
最小/最大净值、轨迹与冲突结论都有独立证据。
"""

import itertools
import unittest

from reverse_accounting import (
    Bucket,
    LayerSpec,
    MappingSnapshot,
    Record,
    reverse_replay,
)
from reverse_accounting.engine import ReverseAccountingError

BUCKETS = [
    Bucket(0, 10),
    Bucket(10, 20),
    Bucket(20, 30),
    Bucket(30, 40),
    Bucket(40, 50),
]


def route_groups(records, snapshots):
    """独立复现路由规则，返回 record_id -> group。"""

    snaps = sorted(snapshots, key=lambda s: s.effective_at)
    by_id = {r.record_id: r for r in records}
    insert_group = {}
    result = {}
    for r in records:
        if r.is_retraction:
            result[r.record_id] = insert_group[by_id[r.retracts].record_id]
            continue
        active = None
        for snap in snaps:
            if snap.effective_at <= r.timestamp:
                active = snap
            else:
                break
        insert_group[r.record_id] = active.key_to_group[r.key]
        result[r.record_id] = insert_group[r.record_id]
    return result


def brute_replay(buckets, snapshots, records, layers, target):
    """全枚举未知赋值，返回 (可行赋值列表, 每组目标净值列表)。"""

    unknowns = [r for r in records if r.is_unknown]
    ids = [r.record_id for r in unknowns]
    groups = route_groups(records, snapshots)
    by_id = {r.record_id: r for r in records}

    def bucket_idx(ts):
        for i, b in enumerate(buckets):
            if b.contains(ts):
                return i
        raise AssertionError

    def signed_value(r, assignment):
        if r.is_retraction:
            original = by_id[r.retracts]
            v = (
                assignment[original.record_id]
                if original.is_unknown
                else original.value
            )
            return -v
        return assignment[r.record_id] if r.is_unknown else r.value

    feasible = []
    for combo in itertools.product(
        *[range(r.domain[0], r.domain[1] + 1) for r in unknowns]
    ):
        assignment = dict(zip(ids, combo))
        ok = True
        for layer in layers:
            for (group, start, end), rhs in layer.aggregates.items():
                span = {
                    i
                    for i, b in enumerate(buckets)
                    if start <= b.start and b.end <= end
                }
                total = 0
                for r in records:
                    if groups[r.record_id] != group:
                        continue
                    if bucket_idx(r.timestamp) not in span:
                        continue
                    total += signed_value(r, assignment)
                if total != rhs:
                    ok = False
                    break
            if not ok:
                break
        if ok:
            feasible.append(assignment)

    t_start, t_end = target
    target_span = {
        i
        for i, b in enumerate(buckets)
        if t_start <= b.start and b.end <= t_end
    }
    per_group = {}
    group_names = sorted(set(groups.values()))
    for g in group_names:
        nets = []
        for assignment in feasible:
            net = 0
            for r in records:
                if groups[r.record_id] != g:
                    continue
                if bucket_idx(r.timestamp) not in target_span:
                    continue
                net += signed_value(r, assignment)
            nets.append(net)
        if nets:
            per_group[g] = nets
    return feasible, per_group


def make_scenario():
    snapshots = [MappingSnapshot(0, {"k1": "A", "k2": "B"})]
    records = [
        Record("x", 5, "k1", domain=(1, 6)),     # A b0, 未知 x
        Record("y", 15, "k2", domain=(2, 5)),    # B b1, 未知 y
        Record("c1", 25, "k1", value=4),         # A b2
        Record("c2", 35, "k2", value=7),         # B b3
        Record("undo_x", 22, "k1", retracts="x"),  # A b2, -x
        Record("z", 45, "k1", domain=(0, 3)),    # A b4, 未知 z
    ]
    return snapshots, records


class AggregationTest(unittest.TestCase):
    def test_unequal_folded_intervals_and_extremes(self):
        snapshots, records = make_scenario()
        # fine 层在单桶区间上锁定 x；folded 层把 b1..b3 折叠成一个
        # 不等长区间 [10,40) 锁定 y。
        layers = [
            LayerSpec("fine", {
                ("A", 20, 30): 0,   # 4 - x = 0 => x = 4
            }),
            LayerSpec("folded", {
                # B 在 [10,40)：y（b1） + 7（b3 的 c2）= y + 7
                ("B", 10, 40): 10,  # => y = 3
            }),
        ]
        sol = reverse_replay(BUCKETS, snapshots, records, layers, (0, 50))
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.witness["x"], 4)
        self.assertEqual(sol.witness["y"], 3)

        brute_feasible, brute_nets = brute_replay(
            BUCKETS, snapshots, records, layers, (0, 50)
        )
        self.assertTrue(brute_feasible)
        for group, result in sol.groups.items():
            vals = brute_nets[group]
            self.assertEqual(result.min_net, min(vals))
            self.assertEqual(result.max_net, max(vals))
            self.assertEqual(result.min_trajectory.net, min(vals))
            self.assertEqual(result.max_trajectory.net, max(vals))
            # 轨迹赋值必须属于暴力可行集合。
            self.assertIn(result.min_trajectory.assignment, brute_feasible)
            self.assertIn(result.max_trajectory.assignment, brute_feasible)
            # 轨迹事件净值之和必须等于声明净值。
            for traj in (result.min_trajectory, result.max_trajectory):
                self.assertEqual(
                    sum(e.signed_value for e in traj.events), traj.net
                )

    def test_unconstrained_unknowns_give_full_domain_extremes(self):
        snapshots, records = make_scenario()
        layers = [LayerSpec("empty", {})]
        sol = reverse_replay(BUCKETS, snapshots, records, layers, (0, 50))
        self.assertTrue(sol.feasible)
        brute_feasible, brute_nets = brute_replay(
            BUCKETS, snapshots, records, layers, (0, 50)
        )
        # 无约束时笛卡尔积全部可行：6 * 4 * 4 = 96 个赋值。
        self.assertEqual(len(brute_feasible), 6 * 4 * 4)
        for group, result in sol.groups.items():
            vals = brute_nets[group]
            self.assertEqual((result.min_net, result.max_net),
                             (min(vals), max(vals)))

    def test_target_subinterval_filters_events(self):
        snapshots, records = make_scenario()
        layers = [LayerSpec("empty", {})]
        # 目标只覆盖 b2..b3 [20,40)
        sol = reverse_replay(BUCKETS, snapshots, records, layers, (20, 40))
        _, brute_nets = brute_replay(
            BUCKETS, snapshots, records, layers, (20, 40)
        )
        for group, result in sol.groups.items():
            vals = brute_nets[group]
            self.assertEqual((result.min_net, result.max_net),
                             (min(vals), max(vals)))
            for traj in (result.min_trajectory, result.max_trajectory):
                for ev in traj.events:
                    self.assertTrue(20 <= ev.timestamp < 40)

    def test_multi_layer_shared_values_consistent(self):
        snapshots, records = make_scenario()
        # 三层覆盖不同底桶，但 x、z 是跨层共享的同一套取值。
        layers = [
            LayerSpec("l1", {("A", 0, 10): 5}),       # x = 5
            LayerSpec("l2", {("A", 40, 50): 2}),      # z = 2
            LayerSpec("l3", {
                # A 在 [0,50)：x + (4 - x) + z = 4 + z = 6
                ("A", 0, 50): 6,
            }),
        ]
        sol = reverse_replay(BUCKETS, snapshots, records, layers, (0, 50))
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.witness["x"], 5)
        self.assertEqual(sol.witness["z"], 2)
        # 任意轨迹中 x 的插入与撤回共享同一取值。
        a = sol.groups["A"]
        for traj in (a.min_trajectory, a.max_trajectory):
            signed = {e.record_id: e.signed_value for e in traj.events}
            self.assertEqual(signed["x"], traj.assignment["x"])
            self.assertEqual(signed["undo_x"], -traj.assignment["x"])

    def test_layer_individually_feasible_but_jointly_conflicting(self):
        snapshots, records = make_scenario()
        layers = [
            LayerSpec("says_x_2", {("A", 0, 10): 2}),   # x = 2
            LayerSpec("says_x_5", {("A", 0, 10): 5}),   # x = 5
        ]
        sol = reverse_replay(BUCKETS, snapshots, records, layers, (0, 50))
        self.assertFalse(sol.feasible)
        self.assertTrue(all(d.feasible for d in sol.layer_diagnostics))
        self.assertTrue(sol.conflict.present)
        self.assertIn("x", sol.conflict.shared_record_ids)
        self.assertEqual(
            sol.conflict.shared_buckets,
            ((0, 10),),
        )
        self.assertEqual(
            set(sol.conflict.conflicting_layers),
            {"says_x_2", "says_x_5"},
        )
        self.assertEqual(sol.groups, {})

    def test_layer_self_infeasible_is_not_reported_as_joint_conflict(self):
        snapshots, records = make_scenario()
        layers = [
            LayerSpec("bad", {("A", 0, 10): 999}),  # x∈[1,6] 不可能为 999
            LayerSpec("ok", {("A", 0, 10): 3}),
        ]
        sol = reverse_replay(BUCKETS, snapshots, records, layers, (0, 50))
        self.assertFalse(sol.feasible)
        self.assertFalse(sol.conflict.present)
        diag = {d.layer: d.feasible for d in sol.layer_diagnostics}
        self.assertEqual(diag, {"bad": False, "ok": True})
        self.assertTrue(diag["bad"] is False)
        self.assertTrue(diag["ok"] is True)

    def test_partial_aggregates_leave_other_groups_free(self):
        snapshots, records = make_scenario()
        layers = [LayerSpec("only_a", {("A", 0, 10): 6})]  # x = 6
        sol = reverse_replay(BUCKETS, snapshots, records, layers, (0, 50))
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.witness["x"], 6)
        # y 未被约束，可在整个域 [2,5] 自由取端点。
        b = sol.groups["B"]
        _, brute_nets = brute_replay(
            BUCKETS, snapshots, records, layers, (0, 50)
        )
        self.assertEqual((b.min_net, b.max_net),
                         (min(brute_nets["B"]), max(brute_nets["B"])))


class BoundaryAlignmentTest(unittest.TestCase):
    def setUp(self):
        self.snapshots = [MappingSnapshot(0, {"k": "G"})]

    def test_target_must_align_with_bucket_boundary(self):
        records = [Record("a", 2, "k", value=1)]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 15),
            )

    def test_layer_interval_must_align(self):
        records = [Record("a", 2, "k", value=1)]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {("G", 0, 15): 1})], (0, 20),
            )

    def test_non_contiguous_buckets_rejected(self):
        bad_buckets = [Bucket(0, 10), Bucket(12, 20)]
        records = [Record("a", 2, "k", value=1)]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                bad_buckets, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )

    def test_timestamp_outside_buckets_rejected(self):
        records = [Record("a", 99, "k", value=1)]
        with self.assertRaises(ReverseAccountingError):
            reverse_replay(
                BUCKETS, self.snapshots, records,
                [LayerSpec("p", {})], (0, 10),
            )

    def test_tuple_buckets_accepted(self):
        records = [Record("a", 2, "k", value=1)]
        sol = reverse_replay(
            [(0, 10), (10, 20)], self.snapshots, records,
            [LayerSpec("p", {("G", 0, 10): 1})], (0, 20),
        )
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.groups["G"].min_net, 1)


if __name__ == "__main__":
    unittest.main()
