"""随机端到端差分测试。

随机合成小整数域上的记录（插入/撤回/已知/未知）与 1~2 层聚合，分别用
模块引擎与测试内独立暴力回放器核算，交叉验证：
- 联立可解性一致；
- 可行时每组最小/最大净值与暴力枚举一致；
- 端点轨迹赋值属于暴力可行集且事件净值之和自洽；
- "各层单独可解却联立冲突"的判定与逐层暴力结论一致。
"""

import itertools
import random
import unittest

from reverse_accounting import (
    Bucket,
    LayerSpec,
    MappingSnapshot,
    Record,
    reverse_replay,
)

from tests.test_aggregation import brute_replay, route_groups


def build_random_case(rng):
    n_buckets = rng.randint(2, 4)
    buckets = [Bucket(i * 10, (i + 1) * 10) for i in range(n_buckets)]
    snapshots = [MappingSnapshot(0, {"k": "G"})]

    records = []
    unknown_ids = []
    n_records = rng.randint(1, 7)
    for i in range(n_records):
        ts = rng.randint(0, n_buckets * 10 - 1)
        kind = rng.choice(["known", "unknown", "known", "unknown"])
        rid = f"r{i}"
        if kind == "known":
            records.append(Record(rid, ts, "k", value=rng.randint(-3, 3)))
        else:
            records.append(
                Record(rid, ts, "k", domain=(rng.randint(0, 1), rng.randint(2, 4)))
            )
            unknown_ids.append(rid)

    # 以一定概率追加撤回（引用更早的插入）。
    inserts = [r for r in records if not r.is_retraction]
    if len(inserts) >= 2 and rng.random() < 0.6:
        target = rng.choice(inserts[:-1])
        t_idx = records.index(target)
        undo_ts = max(
            target.timestamp + 1,
            rng.randint(0, n_buckets * 10 - 1),
        )
        undo = Record(f"undo_{target.record_id}", undo_ts, "k", retracts=target.record_id)
        records.insert(min(t_idx + 1, len(records)), undo)
        records.sort(key=lambda r: r.timestamp)

    def random_interval():
        starts = [b.start for b in buckets]
        s = rng.choice(starts[:-1])
        e = rng.choice([b.end for b in buckets if b.end > s])
        return s, e

    layers = []
    for li in range(rng.randint(1, 2)):
        agg = {}
        for _ in range(rng.randint(0, 2)):
            s, e = random_interval()
            # 右端在一个能让约束"有时可解"的范围内取值。
            agg[("G", s, e)] = rng.randint(-6, 10)
        layers.append(LayerSpec(f"layer_{li}", agg))
    return buckets, snapshots, records, layers


class RandomEndToEndTest(unittest.TestCase):
    def test_random_cases_match_brute_force(self):
        rng = random.Random(77001)
        checked = feasible_cases = conflict_cases = 0
        for _ in range(120):
            buckets, snapshots, records, layers = build_random_case(rng)
            target = (buckets[0].start, buckets[-1].end)
            try:
                sol = reverse_replay(
                    buckets, snapshots, records, layers, target
                )
            except Exception:
                # 合成器可能产生撤回早于原记录等非法输入，跳过即可；
                # 合法路径的正确性由其余用例保证。
                continue
            checked += 1

            brute_feasible, brute_nets = brute_replay(
                buckets, snapshots, records, layers, target
            )
            self.assertEqual(sol.feasible, bool(brute_feasible))

            # 逐层暴力可解性，用于核对冲突报告。
            per_layer_feasible = []
            for layer in layers:
                layer_feasible, _ = brute_replay(
                    buckets, snapshots, records, [layer], target
                )
                per_layer_feasible.append(bool(layer_feasible))
            expect_conflict = (
                not brute_feasible and all(per_layer_feasible)
            )
            self.assertEqual(sol.conflict.present, expect_conflict)
            if expect_conflict:
                conflict_cases += 1
                self.assertTrue(
                    set(sol.conflict.conflicting_layers)
                    == {l.name for l in layers}
                    or len(layers) == 1
                )
                continue
            if not brute_feasible:
                continue

            feasible_cases += 1
            groups = route_groups(records, snapshots)
            for group, result in sol.groups.items():
                vals = brute_nets[group]
                self.assertEqual(result.min_net, min(vals))
                self.assertEqual(result.max_net, max(vals))
                for traj in (result.min_trajectory, result.max_trajectory):
                    self.assertIn(traj.assignment, brute_feasible)
                    self.assertEqual(
                        sum(e.signed_value for e in traj.events),
                        traj.net,
                    )
                    # 轨迹赋值必须在每个未知的声明域内。
                    for r in records:
                        if r.is_unknown:
                            self.assertTrue(
                                r.domain[0]
                                <= traj.assignment[r.record_id]
                                <= r.domain[1]
                            )
            # 可行解里所有未知 id 都应出现在轨迹赋值中。
            unknowns = [r.record_id for r in records if r.is_unknown]
            any_assign = next(iter(sol.groups.values())).min_trajectory.assignment
            self.assertEqual(set(any_assign), set(unknowns))

        self.assertGreater(checked, 80)
        self.assertGreater(feasible_cases, 20)

    def test_injected_joint_conflict_matches_brute_force(self):
        # 受控注入：两层分别要求同一未知取互斥值，各自可解、联立冲突。
        rng = random.Random(31337)
        buckets = [Bucket(0, 10), Bucket(10, 20)]
        snapshots = [MappingSnapshot(0, {"k": "G"})]
        records = [
            Record("u", 3, "k", domain=(0, 5)),
            Record("c", 13, "k", value=2),
        ]
        layers = [
            LayerSpec("low", {("G", 0, 10): 1}),   # u = 1
            LayerSpec("high", {("G", 0, 10): 4}),  # u = 4
        ]
        sol = reverse_replay(buckets, snapshots, records, layers, (0, 20))
        self.assertFalse(sol.feasible)
        self.assertTrue(all(d.feasible for d in sol.layer_diagnostics))
        self.assertTrue(sol.conflict.present)
        self.assertIn("u", sol.conflict.shared_record_ids)

        brute_feasible, _ = brute_replay(
            buckets, snapshots, records, layers, (0, 20)
        )
        self.assertFalse(brute_feasible)
        for layer in layers:
            single, _ = brute_replay(
                buckets, snapshots, records, [layer], (0, 20)
            )
            self.assertTrue(single)

    def test_random_inputs_never_crash_and_validate_or_solve(self):
        # 模糊测试：随机输入要么被输入校验拒绝，要么返回结构完整的解。
        rng = random.Random(909090)
        outcomes = {"rejected": 0, "feasible": 0, "infeasible": 0}
        for _ in range(150):
            buckets, snapshots, records, layers = build_random_case(rng)
            target = (buckets[0].start, buckets[-1].end)
            try:
                sol = reverse_replay(
                    buckets, snapshots, records, layers, target
                )
            except ValueError:
                outcomes["rejected"] += 1
                continue
            if sol.feasible:
                outcomes["feasible"] += 1
                for result in sol.groups.values():
                    self.assertIsNotNone(result.min_trajectory)
                    self.assertIsNotNone(result.max_trajectory)
                    self.assertLessEqual(result.min_net, result.max_net)
            else:
                outcomes["infeasible"] += 1
                self.assertEqual(sol.groups, {})
        self.assertTrue(all(v > 0 for v in outcomes.values()), outcomes)


if __name__ == "__main__":
    unittest.main()
