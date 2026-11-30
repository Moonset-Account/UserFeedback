"""orchestrator 模块测试。

覆盖：
* 正常单档位/多档位编排与填充计费；
* 切档停顿、字典序择优、最坏填充最优；
* 不可拆组、窗口边界（截止时刻恰好落位）、零填充、空记录；
* 多到达记录交错下的共同时间表与独立回放；
* 不可行时的冲突窗口与容量；
* 输入校验；
* 随机小实例与独立穷举参考实现的交叉核对。
"""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from orchestrator import (
    PAUSE_LABEL,
    Arrival,
    ArrivalRecord,
    Conflict,
    InfeasibleScheduleError,
    OrchestrationError,
    Orchestrator,
    TierConfig,
    build_common_timetable,
)

from brute_force import brute_force_solve


def make_record(record_id, specs):
    """specs: (id, size, arrival[, group_id]) 元组列表。"""

    arrivals = []
    for spec in specs:
        arrivals.append(Arrival(*spec))
    return ArrivalRecord(record_id, tuple(arrivals))


class BasicSchedulingTests(unittest.TestCase):
    def test_single_tier_exact_fill_zero_padding(self):
        tiers = [TierConfig("L", 3)]
        record = make_record("r1", [("n1", 2, 0), ("n2", 1, 0)])
        result = build_common_timetable(tiers, [record], wait_limit=5, switch_pause=0)
        self.assertEqual(result.optimal_provisioned_cells, 3)
        self.assertEqual(result.worst_padding, 0)
        self.assertEqual(result.timetable.slot_codes, ("L", "L", "L"))
        replay = result.replays[0]
        self.assertEqual(replay.used_cells, 3)
        self.assertEqual(replay.padding_cells, 0)

    def test_padding_charged_on_unused_cells(self):
        tiers = [TierConfig("L", 4)]
        record = make_record("r1", [("n1", 1, 0)])
        result = build_common_timetable(tiers, [record], wait_limit=5, switch_pause=0)
        # 只有一个 4-cell 块可用，1 个使用 + 3 个填充。
        self.assertEqual(result.optimal_provisioned_cells, 4)
        self.assertEqual(result.worst_padding, 3)
        self.assertEqual(result.padding_by_record["r1"], 3)

    def test_two_blocks_demand(self):
        tiers = [TierConfig("L", 2)]
        # n1 窗口 [0,3]，n2 到达 2、窗口 [2,5]；两个 2-cell 块覆盖 0..3。
        record = make_record(
            "r1", [("n1", 2, 0), ("n2", 2, 2)]
        )
        result = build_common_timetable(tiers, [record], wait_limit=3, switch_pause=0)
        self.assertEqual(result.optimal_provisioned_cells, 4)
        self.assertEqual(result.timetable.slot_codes, ("L", "L", "L", "L"))
        self.assertEqual(result.worst_padding, 0)
        placements = {(p.start_cell, p.end_cell) for p in result.replays[0].placements}
        self.assertEqual(placements, {(0, 1), (2, 3)})


class SwitchPauseTests(unittest.TestCase):
    def test_pause_inserted_between_different_tiers(self):
        # 两个 2-cell 通知窗口相距较远，单档位连续两块会产生填充；
        # 切到 B 档位时中间必须出现停顿 cell。
        tiers = [TierConfig("A", 2), TierConfig("B", 2)]
        record = make_record(
            "r1", [("n1", 1, 0), ("n2", 1, 4)]
        )
        result = build_common_timetable(tiers, [record], wait_limit=3, switch_pause=1)
        codes = result.timetable.slot_codes
        self.assertIn(PAUSE_LABEL, codes)
        # 停顿不承载任何落位。
        pause_positions = [i for i, c in enumerate(codes) if c == PAUSE_LABEL]
        used = {
            cell
            for p in result.replays[0].placements
            for cell in range(p.start_cell, p.end_cell + 1)
        }
        for pos in pause_positions:
            self.assertNotIn(pos, used)
        # 相邻异档位块之间停顿数恰好为 switch_pause。
        for prev, nxt in zip(result.timetable.blocks, result.timetable.blocks[1:]):
            if prev.tier != nxt.tier:
                self.assertEqual(nxt.start_cell - prev.end_cell - 1, 1)

    def test_no_pause_within_same_tier_run(self):
        tiers = [TierConfig("A", 2)]
        record = make_record("r1", [("n1", 2, 0), ("n2", 2, 0)])
        result = build_common_timetable(tiers, [record], wait_limit=8, switch_pause=2)
        codes = result.timetable.slot_codes
        self.assertNotIn(PAUSE_LABEL, codes)
        self.assertEqual(len(result.timetable.blocks), 2)


class LexicographicTests(unittest.TestCase):
    def test_lexicographic_tie_break(self):
        # 两个档位容量相同；单条 size=1 通知，两个方案供应量一致。
        tiers = [TierConfig("A", 2), TierConfig("B", 2)]
        record = make_record("r1", [("n1", 1, 0)])
        result = build_common_timetable(tiers, [record], wait_limit=5, switch_pause=0)
        # 字典序 A < B。
        self.assertEqual(result.timetable.slot_codes, ("A", "A"))

    def test_worst_case_padding_objective(self):
        # r1 需要 3 cell，r2 只需要 1 cell；共同表至少 3 个供应 cell。
        tiers = [TierConfig("L", 3)]
        r1 = make_record("r1", [("n1", 3, 0)])
        r2 = make_record("r2", [("m1", 1, 0)])
        result = build_common_timetable(
            tiers, [r1, r2], wait_limit=5, switch_pause=0
        )
        self.assertEqual(result.optimal_provisioned_cells, 3)
        self.assertEqual(result.padding_by_record["r1"], 0)
        self.assertEqual(result.padding_by_record["r2"], 2)
        self.assertEqual(result.worst_padding, 2)


class GroupTests(unittest.TestCase):
    def test_group_kept_contiguous_in_one_block(self):
        tiers = [TierConfig("L", 3)]
        record = make_record(
            "r1",
            [
                ("n1", 2, 0, "g1"),
                ("n2", 2, 0, "g1"),
            ],
        )
        # 组共 4 cell，单块只有 3，需要更大档位。
        tiers_big = [TierConfig("L", 4)]
        result = build_common_timetable(
            tiers_big, [record], wait_limit=5, switch_pause=0
        )
        placement = result.replays[0].placements[0]
        self.assertEqual(placement.item_id, "group:g1")
        self.assertEqual(placement.size, 4)
        self.assertEqual(placement.member_ids, ("n1", "n2"))
        # 整组必须落在同一个档位块内。
        block = result.timetable.blocks[placement.block_index]
        self.assertGreaterEqual(placement.start_cell, block.start_cell)
        self.assertLessEqual(placement.end_cell, block.end_cell)

    def test_group_cannot_split_across_blocks(self):
        tiers = [TierConfig("L", 2)]
        record = make_record(
            "r1", [("n1", 2, 0, "g1"), ("n2", 2, 0, "g1")]
        )
        with self.assertRaises(InfeasibleScheduleError) as ctx:
            build_common_timetable(tiers, [record], wait_limit=8, switch_pause=0)
        reasons = " ".join(c.reason for c in ctx.exception.conflicts)
        self.assertIn("不可拆组", reasons)
        for conflict in ctx.exception.conflicts:
            self.assertGreater(conflict.required_capacity, conflict.available_capacity)

    def test_group_window_uses_arrival_extremes(self):
        tiers = [TierConfig("L", 6)]
        record = make_record(
            "r1",
            [
                ("n1", 2, 2, "g1"),
                ("n2", 2, 0, "g1"),
            ],
        )
        # release = max(arrival) = 2, deadline = 0 + W。
        result = build_common_timetable(
            tiers, [record], wait_limit=5, switch_pause=0
        )
        placement = result.replays[0].placements[0]
        self.assertEqual(placement.item_id, "group:g1")
        self.assertEqual(placement.size, 4)
        # 落位不得早于最晚到达时刻 2，不得晚于最早截止时刻 5。
        self.assertGreaterEqual(placement.start_cell, 2)
        self.assertLessEqual(placement.end_cell, 5)


class WindowBoundaryTests(unittest.TestCase):
    def test_deadline_boundary_exact_fit(self):
        tiers = [TierConfig("L", 2)]
        # arrival=2, W=3 -> 窗口 [2,5]；连续两块覆盖 0..3，块 2-3 是最早可行落位。
        record = make_record("r1", [("n1", 2, 2)])
        result = build_common_timetable(
            tiers, [record], wait_limit=3, switch_pause=0
        )
        placement = result.replays[0].placements[0]
        self.assertEqual((placement.start_cell, placement.end_cell), (2, 3))

    def test_placement_respects_release_time(self):
        tiers = [TierConfig("L", 2)]
        record = make_record("r1", [("n1", 2, 2)])
        result = build_common_timetable(
            tiers, [record], wait_limit=3, switch_pause=0
        )
        placement = result.replays[0].placements[0]
        self.assertGreaterEqual(placement.start_cell, 2)

    def test_window_shorter_than_size_is_infeasible(self):
        tiers = [TierConfig("L", 5)]
        record = make_record("r1", [("n1", 4, 0)])
        with self.assertRaises(InfeasibleScheduleError) as ctx:
            build_common_timetable(tiers, [record], wait_limit=2, switch_pause=0)
        conflict = ctx.exception.conflicts[0]
        self.assertEqual(conflict.window, (0, 2))
        self.assertEqual(conflict.required_capacity, 4)
        self.assertEqual(conflict.available_capacity, 3)


class MultiRecordInterleaveTests(unittest.TestCase):
    def test_common_timetable_serves_two_interleaved_records(self):
        tiers = [TierConfig("L", 3)]
        r1 = make_record("r1", [("n1", 3, 0)])
        r2 = make_record(
            "r2", [("m1", 1, 0), ("m2", 2, 1)]
        )
        result = build_common_timetable(
            tiers, [r1, r2], wait_limit=4, switch_pause=0
        )
        self.assertEqual(result.optimal_provisioned_cells, 3)
        self.assertEqual(result.padding_by_record["r1"], 0)
        self.assertEqual(result.padding_by_record["r2"], 0)
        # 两条记录的回放互相独立：都使用同一张表但各自落位。
        for replay in result.replays:
            cells = [
                cell
                for p in replay.placements
                for cell in range(p.start_cell, p.end_cell + 1)
            ]
            self.assertEqual(len(cells), len(set(cells)))

    def test_replay_is_independent_and_deterministic(self):
        tiers = [TierConfig("L", 2)]
        r1 = make_record("r1", [("n1", 1, 0), ("n2", 1, 0)])
        r2 = make_record("r2", [("m1", 2, 0)])
        orch = Orchestrator(tiers, wait_limit=4, switch_pause=0)
        orch.add_record(r1)
        orch.add_record(r2)
        result = orch.solve()

        replay_a = orch.replay(result.timetable, "r1")
        replay_b = orch.replay(result.timetable, "r1")
        self.assertEqual(replay_a, replay_b)
        replay_r2 = orch.replay(result.timetable, "r2")
        self.assertEqual(replay_r2.used_cells, 2)
        # r1 与 r2 独立使用相同 cell 区间是允许的。
        r1_cells = sorted(
            cell
            for p in replay_a.placements
            for cell in range(p.start_cell, p.end_cell + 1)
        )
        r2_cells = sorted(
            cell
            for p in replay_r2.placements
            for cell in range(p.start_cell, p.end_cell + 1)
        )
        self.assertEqual(r1_cells, r2_cells)

    def test_conflicting_records_raise_with_window_and_capacity(self):
        tiers = [TierConfig("L", 2)]
        r1 = make_record("r1", [("n1", 2, 0), ("n2", 2, 0)])
        r2 = make_record("r2", [("m1", 2, 0)])
        # 两个记录各自需要在 [0,W] 内放下 4 / 2 个 cell；
        # W=2 时时间轴只有 3 cell，r1 内在不可行。
        with self.assertRaises(InfeasibleScheduleError) as ctx:
            build_common_timetable(
                tiers, [r1, r2], wait_limit=2, switch_pause=0
            )
        self.assertTrue(ctx.exception.conflicts)
        conflict = ctx.exception.conflicts[0]
        self.assertIsInstance(conflict, Conflict)
        self.assertEqual(conflict.record_id, "r1")
        self.assertGreater(conflict.required_capacity, conflict.available_capacity)


class EmptyAndValidationTests(unittest.TestCase):
    def test_empty_record_padding_zero(self):
        tiers = [TierConfig("L", 3)]
        record = ArrivalRecord("empty", ())
        result = build_common_timetable(
            tiers, [record], wait_limit=3, switch_pause=0
        )
        self.assertEqual(result.optimal_provisioned_cells, 0)
        self.assertEqual(result.timetable.slot_codes, ())
        self.assertEqual(result.worst_padding, 0)
        self.assertEqual(result.replays[0].placements, ())

    def test_invalid_config_raises(self):
        with self.assertRaises(OrchestrationError):
            Orchestrator([], wait_limit=3, switch_pause=0)
        with self.assertRaises(OrchestrationError):
            Orchestrator([TierConfig("A", 1)], wait_limit=0, switch_pause=0)
        with self.assertRaises(OrchestrationError):
            Orchestrator([TierConfig("A", 0)], wait_limit=3, switch_pause=0)
        with self.assertRaises(OrchestrationError):
            Orchestrator(
                [TierConfig("A", 1), TierConfig("A", 2)],
                wait_limit=3,
                switch_pause=0,
            )
        with self.assertRaises(OrchestrationError):
            Orchestrator([TierConfig("A", 1)], wait_limit=3, switch_pause=-1)

    def test_invalid_records_raise(self):
        orch = Orchestrator([TierConfig("A", 2)], wait_limit=3, switch_pause=0)
        with self.assertRaises(OrchestrationError):
            orch.add_record(make_record("r", [("n", 0, 0)]))
        with self.assertRaises(OrchestrationError):
            orch.add_record(make_record("r", [("n", 1, -1)]))
        orch.add_record(make_record("r", [("n", 1, 0)]))
        with self.assertRaises(OrchestrationError):
            orch.add_record(make_record("r", [("m", 1, 0)]))
        with self.assertRaises(OrchestrationError):
            orch.add_record(
                ArrivalRecord(
                    "dup",
                    (Arrival("n", 1, 0), Arrival("n", 1, 0)),
                )
            )
        # 已登记合法记录时 solve 正常，不再抛错。
        result = orch.solve()
        self.assertEqual(result.optimal_provisioned_cells, 2)
        empty = Orchestrator([TierConfig("A", 2)], wait_limit=3, switch_pause=0)
        with self.assertRaises(OrchestrationError):
            empty.solve()


class BruteForceCrossCheckTests(unittest.TestCase):
    def test_fixed_instances_match_brute_force(self):
        scenarios = [
            # (tiers, records, W, pause)
            (
                [TierConfig("A", 2), TierConfig("B", 3)],
                [make_record("r1", [("n1", 2, 0), ("n2", 1, 1)])],
                5,
                1,
            ),
            (
                [TierConfig("A", 2)],
                [
                    make_record("r1", [("n1", 1, 0)]),
                    make_record("r2", [("m1", 2, 0), ("m2", 1, 1)]),
                ],
                4,
                0,
            ),
            (
                [TierConfig("A", 2), TierConfig("B", 2)],
                # size=3 的通知在 2-cell 档位上必然不可行，用于验证双方都判不可行。
                [make_record("r1", [("n1", 3, 0)])],
                6,
                1,
            ),
            (
                [TierConfig("A", 3)],
                [
                    make_record(
                        "r1",
                        [("n1", 2, 0, "g1"), ("n2", 1, 1, "g1")],
                    )
                ],
                4,
                0,
            ),
        ]
        for tiers, records, wait_limit, pause in scenarios:
            with self.subTest(tiers=tiers, w=wait_limit, pause=pause):
                horizon = max(
                    arr.arrival + wait_limit
                    for r in records
                    for arr in r.arrivals
                )
                bound_orch = Orchestrator(tiers, wait_limit, pause)
                for record in records:
                    bound_orch.add_record(record)
                upper = bound_orch._upper_bound_provisioned(horizon)
                reference = brute_force_solve(
                    tiers,
                    records,
                    wait_limit,
                    pause,
                    max_provisioned=upper,
                )
                try:
                    result = build_common_timetable(
                        tiers, records, wait_limit, pause
                    )
                except InfeasibleScheduleError:
                    self.assertIsNone(reference)
                    continue
                self.assertIsNotNone(reference)
                ref_provisioned, ref_codes = reference
                self.assertEqual(
                    result.optimal_provisioned_cells, ref_provisioned
                )
                self.assertEqual(result.timetable.slot_codes, ref_codes)

    def test_random_instances_match_brute_force(self):
        rng = random.Random(20261201)
        tier_names = ["A", "B"]
        for trial in range(40):
            cap_a = rng.randint(1, 3)
            cap_b = rng.randint(1, 3)
            tiers = [TierConfig("A", cap_a), TierConfig("B", cap_b)]
            pause = rng.randint(0, 1)
            wait_limit = rng.randint(2, 5)
            records = []
            for rid in range(rng.randint(1, 2)):
                specs = []
                for nid in range(rng.randint(1, 3)):
                    size = rng.randint(1, 2)
                    arrival = rng.randint(0, 2)
                    specs.append((f"r{rid}-n{nid}", size, arrival))
                records.append(make_record(f"rec{rid}", specs))

            horizon = max(
                arr.arrival + wait_limit
                for r in records
                for arr in r.arrivals
            )
            bound_orch = Orchestrator(tiers, wait_limit, pause)
            for record in records:
                bound_orch.add_record(record)
            upper = bound_orch._upper_bound_provisioned(horizon)
            reference = brute_force_solve(
                tiers,
                records,
                wait_limit,
                pause,
                max_provisioned=upper,
            )
            try:
                result = build_common_timetable(
                    tiers, records, wait_limit, pause
                )
            except InfeasibleScheduleError:
                self.assertIsNone(
                    reference,
                    msg=f"trial {trial}: solver infeasible but brute force found {reference}",
                )
                continue
            self.assertIsNotNone(
                reference,
                msg=f"trial {trial}: solver found {result.timetable.slot_codes} but brute force infeasible",
            )
            ref_provisioned, ref_codes = reference
            self.assertEqual(
                result.optimal_provisioned_cells,
                ref_provisioned,
                msg=f"trial {trial}",
            )
            self.assertEqual(
                result.timetable.slot_codes,
                ref_codes,
                msg=f"trial {trial}",
            )

    def test_random_instances_with_groups_match_brute_force(self):
        rng = random.Random(424242)
        for trial in range(30):
            cap = rng.randint(2, 4)
            tiers = [TierConfig("A", cap), TierConfig("B", rng.randint(2, 4))]
            pause = rng.randint(0, 1)
            wait_limit = rng.randint(3, 6)
            specs = []
            # 随机把部分通知并入同一不可拆组。
            group_id = "gx" if rng.random() < 0.7 else None
            for nid in range(rng.randint(1, 3)):
                size = rng.randint(1, 2)
                arrival = rng.randint(0, 2)
                gid = group_id if group_id and rng.random() < 0.8 else None
                specs.append((f"n{nid}", size, arrival, gid))
            records = [make_record("r1", specs)]
            horizon = max(s[2] + wait_limit for s in specs)
            bound_orch = Orchestrator(tiers, wait_limit, pause)
            bound_orch.add_record(records[0])
            upper = bound_orch._upper_bound_provisioned(horizon)
            reference = brute_force_solve(
                tiers, records, wait_limit, pause, max_provisioned=upper
            )
            try:
                result = build_common_timetable(
                    tiers, records, wait_limit, pause
                )
            except InfeasibleScheduleError:
                self.assertIsNone(reference, msg=f"trial {trial}")
                continue
            self.assertIsNotNone(reference, msg=f"trial {trial}")
            self.assertEqual(
                result.optimal_provisioned_cells, reference[0], msg=f"trial {trial}"
            )
            self.assertEqual(
                result.timetable.slot_codes, reference[1], msg=f"trial {trial}"
            )
            # 组内通知在回放中必须保持同一块连续。
            for replay in result.replays:
                for placement in replay.placements:
                    if placement.item_id.startswith("group:"):
                        block = result.timetable.blocks[placement.block_index]
                        self.assertGreaterEqual(
                            placement.start_cell, block.start_cell
                        )
                        self.assertLessEqual(placement.end_cell, block.end_cell)

    def test_random_infeasible_instances_agree(self):
        rng = random.Random(77)
        for _ in range(15):
            tiers = [TierConfig("A", 1)]
            wait_limit = rng.randint(1, 2)
            pause = 0
            specs = [
                (f"n{i}", rng.randint(2, 3), rng.randint(0, 1))
                for i in range(rng.randint(1, 2))
            ]
            records = [make_record("r1", specs)]
            horizon = max(s[2] + wait_limit for s in specs)
            bound_orch = Orchestrator(tiers, wait_limit, pause)
            bound_orch.add_record(records[0])
            upper = bound_orch._upper_bound_provisioned(horizon)
            reference = brute_force_solve(
                tiers,
                records,
                wait_limit,
                pause,
                max_provisioned=upper,
            )
            with self.assertRaises(InfeasibleScheduleError):
                build_common_timetable(tiers, records, wait_limit, pause)
            self.assertIsNone(reference)


class DiagnosticAndReplayTests(unittest.TestCase):
    def test_replay_unknown_record_raises(self):
        orch = Orchestrator([TierConfig("A", 2)], wait_limit=3, switch_pause=0)
        orch.add_record(make_record("r1", [("n1", 1, 0)]))
        result = orch.solve()
        with self.assertRaises(OrchestrationError):
            orch.replay(result.timetable, "missing")

    def test_replay_on_incompatible_timetable_reports_conflict(self):
        orch = Orchestrator([TierConfig("A", 2)], wait_limit=3, switch_pause=0)
        orch.add_record(make_record("r1", [("n1", 1, 0)]))
        result = orch.solve()

        other = Orchestrator([TierConfig("A", 2)], wait_limit=3, switch_pause=0)
        other.add_record(make_record("r2", [("m1", 2, 0), ("m2", 2, 0)]))
        with self.assertRaises(InfeasibleScheduleError) as ctx:
            other.replay(result.timetable, "r2")
        self.assertTrue(ctx.exception.conflicts)
        for conflict in ctx.exception.conflicts:
            self.assertEqual(conflict.record_id, "r2")
            # 容量不足或多通知争抢同一窗口，二者都应给出明确原因。
            self.assertTrue(
                conflict.required_capacity >= conflict.available_capacity
                or conflict.reason
            )
        self.assertTrue(
            any(c.item_id.startswith(("m1", "m2")) for c in ctx.exception.conflicts)
        )

    def test_fragmentation_conflict_branch(self):
        # 三个 size=2 通知窗口都只覆盖两个 2-cell 块，互相争抢；
        # 第四个通知把总需求/总跨度拉平，绕过总量检查后由争抢诊断兜底。
        tiers = [TierConfig("L", 2)]
        record = make_record(
            "r1",
            [
                ("n1", 2, 0),
                ("n2", 2, 0),
                ("n3", 2, 0),
                ("n4", 2, 4),
            ],
        )
        with self.assertRaises(InfeasibleScheduleError) as ctx:
            build_common_timetable(tiers, [record], wait_limit=3, switch_pause=0)
        self.assertTrue(ctx.exception.conflicts)
        reasons = " ".join(c.reason for c in ctx.exception.conflicts)
        self.assertTrue(
            any(
                c.required_capacity > c.available_capacity
                or "争抢" in c.reason
                for c in ctx.exception.conflicts
            ),
            msg=reasons,
        )

    def test_node_limit_raises(self):
        orch = Orchestrator(
            [TierConfig("A", 2), TierConfig("B", 3)],
            wait_limit=6,
            switch_pause=1,
            node_limit=1,
        )
        orch.add_record(
            make_record("r1", [("n1", 2, 0), ("n2", 1, 1), ("n3", 1, 3)])
        )
        with self.assertRaises(OrchestrationError):
            orch.solve()

    def test_medium_instance_smoke(self):
        import time

        tiers = [TierConfig("A", 3), TierConfig("B", 4)]
        r1 = make_record(
            "r1",
            [(f"n{i}", (i % 2) + 1, i) for i in range(6)],
        )
        r2 = make_record(
            "r2",
            [(f"m{i}", (i % 3) + 1, i * 2) for i in range(4)],
        )
        orch = Orchestrator(tiers, wait_limit=12, switch_pause=1)
        orch.add_record(r1)
        orch.add_record(r2)
        start = time.monotonic()
        result = orch.solve()
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 5.0)
        # 每条记录都可独立回放，填充量非负且与 used/provisioned 自洽。
        for replay in result.replays:
            self.assertGreaterEqual(replay.padding_cells, 0)
            self.assertEqual(
                replay.used_cells + replay.padding_cells,
                replay.provisioned_cells,
            )
        self.assertEqual(
            result.worst_padding, max(result.padding_by_record.values())
        )
        # 所有落位都落在声明块内，且停顿 cell 不被占用。
        pause_cells = {
            i
            for i, code in enumerate(result.timetable.slot_codes)
            if code == PAUSE_LABEL
        }
        for replay in result.replays:
            for placement in replay.placements:
                block = result.timetable.blocks[placement.block_index]
                self.assertGreaterEqual(placement.start_cell, block.start_cell)
                self.assertLessEqual(placement.end_cell, block.end_cell)
                for cell in range(placement.start_cell, placement.end_cell + 1):
                    self.assertNotIn(cell, pause_cells)


if __name__ == "__main__":
    unittest.main()
