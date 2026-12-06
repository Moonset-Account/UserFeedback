"""scheduler 的离线合成数据测试（不接触任何真实设备/账户/网络）。

测试里的 ``simulate`` 是与求解器独立的记录复核器：只按 :class:`TickRecord`
重放读取/淘汰/校验，独立核对窗口、连续性、缓存容量、共享命中、截止拍与成本。
"""

from __future__ import annotations

import unittest

from scheduler import (
    BlockWindow,
    InfeasibleSchedule,
    Problem,
    Schedule,
    Task,
    solve,
    tasks_from_objects,
)


def simulate(problem: Problem, schedule: Schedule) -> float:
    """独立重放排程记录，返回重算成本；任何违规直接断言失败。"""
    tasks = {t.name: t for t in problem.tasks}
    pending = set(tasks)
    cache: set[int] = set()
    cost = 0.0
    total_blocks = 0
    total_startups = 0
    assert len(schedule.records) == schedule.horizon
    seen_ticks = set()

    for rec in schedule.records:
        assert rec.tick not in seen_ticks
        seen_ticks.add(rec.tick)
        tick = rec.tick

        # 1) 读取前淘汰：被淘汰块必须此刻确实在缓存中。
        for block in rec.evicted:
            assert block in cache, f"tick {tick}: 淘汰了未缓存的块 {block}"
        cache.difference_update(rec.evicted)

        # 2) 读取：区间连续、每块在窗口内、装入后不超容量。
        if rec.read_interval is None:
            assert rec.blocks_read == ()
            assert rec.startups == 0
        else:
            lo, hi = rec.read_interval
            assert lo <= hi
            assert rec.blocks_read == tuple(range(lo, hi + 1)), "读取必须是连续块"
            assert rec.startups == 1
            for block in rec.blocks_read:
                window = problem.windows.get(block)
                assert window is None or window.contains(tick), (
                    f"tick {tick}: 块 {block} 不在可读窗口"
                )
            cache.update(rec.blocks_read)
            assert len(cache) <= problem.cache_capacity, "缓存超容量"
            cost += (hi - lo + 1) * problem.block_cost + problem.startup_cost
            total_blocks += hi - lo + 1
            total_startups += 1

        assert tuple(sorted(cache)) == rec.cache_after

        # 3) 校验：本拍完成的任务，其全部块必须“此刻”在缓存（淘汰即失效）。
        for name in rec.verified:
            assert name in pending, f"tick {tick}: 任务 {name} 重复完成"
            task = tasks[name]
            assert task.blocks <= cache, (
                f"tick {tick}: 任务 {name} 校验时块未同时在缓存"
            )
            pending.remove(name)

        # 4) 截止拍检查：错过截止拍即违规。
        for name in list(pending):
            assert tasks[name].deadline >= tick, (
                f"tick {tick}: 任务 {name} 已错过截止拍 {tasks[name].deadline}"
            )

    assert not pending, f"仍有任务未完成: {sorted(pending)}"
    assert abs(cost - schedule.total_cost) < 1e-9
    assert total_blocks == schedule.total_blocks_read
    assert total_startups == schedule.total_startups
    return cost


class SchedulerTest(unittest.TestCase):
    def test_single_task_single_contiguous_read(self):
        problem = Problem(
            tasks=[Task("A", frozenset({0, 1, 2}), deadline=2)],
            windows={},
            cache_capacity=3,
            block_cost=2.0,
            startup_cost=5.0,
            num_blocks=3,
        )
        schedule = solve(problem)
        simulate(problem, schedule)
        self.assertEqual(schedule.total_blocks_read, 3)
        self.assertEqual(schedule.total_startups, 1)
        self.assertAlmostEqual(schedule.total_cost, 11.0)
        # 最晚可拖到截止拍完成。
        rec = next(r for r in schedule.records if r.verified)
        self.assertEqual(rec.tick, 2)
        self.assertEqual(rec.verified, ("A",))

    def test_two_tasks_share_cached_block_same_tick(self):
        # A={1,2}, B={2,3}：一次连续读 1..3，两个任务同一拍共享块 2 完成。
        problem = Problem(
            tasks=[
                Task("A", frozenset({1, 2}), deadline=2),
                Task("B", frozenset({2, 3}), deadline=2),
            ],
            windows={},
            cache_capacity=3,
            block_cost=1.0,
            startup_cost=10.0,
            num_blocks=4,
        )
        schedule = solve(problem)
        simulate(problem, schedule)
        self.assertEqual(schedule.total_blocks_read, 3)
        self.assertEqual(schedule.total_startups, 1)
        self.assertAlmostEqual(schedule.total_cost, 13.0)
        verify_recs = [r for r in schedule.records if r.verified]
        self.assertEqual(len(verify_recs), 1)
        self.assertEqual(set(verify_recs[0].verified), {"A", "B"})

    def test_evicted_block_is_not_a_hit_and_must_be_reread(self):
        # 容量 2。A={0,1} 截止 2；C={2,3} 截止 3，与 A 互不相交、占满缓存，
        # 必然把块 1 顶出缓存。B={1,2} 截止 4，但其块 2 的可读窗口只在第 4 拍
        # （[4,4]），B 无法提前完成；等到第 4 拍时块 1 早已被 C 淘汰，必须重读。
        problem = Problem(
            tasks=[
                Task("A", frozenset({0, 1}), deadline=2),
                Task("C", frozenset({2, 3}), deadline=3),
                Task("B", frozenset({1, 2}), deadline=4),
            ],
            windows={2: BlockWindow(3, 4), 3: BlockWindow(3, 3)},
            cache_capacity=2,
            block_cost=1.0,
            startup_cost=10.0,
            num_blocks=4,
        )
        schedule = solve(problem)
        simulate(problem, schedule)
        # 0,1 / 2,3 / 第 4 拍重读块 1 = 5 块次、3 次启动。
        self.assertEqual(schedule.total_blocks_read, 5)
        self.assertEqual(schedule.total_startups, 3)
        self.assertAlmostEqual(schedule.total_cost, 35.0)
        # 块 1 必须被淘汰过，且随后被再次读取（读取过但已淘汰不能当命中）。
        evicted_ever = {b for r in schedule.records for b in r.evicted}
        self.assertIn(1, evicted_ever)
        reads_of_1 = sum(1 for r in schedule.records if 1 in r.blocks_read)
        self.assertEqual(reads_of_1, 2)
        # 块 1 第二次读取只能发生在第 4 拍（B 被窗口约束到该拍才能完成）。
        second_read = [r.tick for r in schedule.records if 1 in r.blocks_read][1]
        self.assertEqual(second_read, 4)
        names = {name for r in schedule.records for name in r.verified}
        self.assertEqual(names, {"A", "B", "C"})

    def test_readable_window_gates_and_infeasible_window(self):
        # 块 1 仅在第 2 拍可读，任务截止拍 3：排程必须把块 1 放到第 2 拍读取。
        problem = Problem(
            tasks=[Task("A", frozenset({0, 1}), deadline=3)],
            windows={1: BlockWindow(2, 2)},
            cache_capacity=2,
            block_cost=1.0,
            startup_cost=1.0,
            num_blocks=2,
        )
        schedule = solve(problem)
        simulate(problem, schedule)
        read_of_1 = next(r for r in schedule.records if 1 in r.blocks_read)
        self.assertEqual(read_of_1.tick, 2)

        # 窗口完全晚于截止拍：无解。
        bad = Problem(
            tasks=[Task("A", frozenset({0, 1}), deadline=1)],
            windows={1: BlockWindow(2, 2)},
            cache_capacity=2,
            block_cost=1.0,
            startup_cost=1.0,
            num_blocks=2,
        )
        with self.assertRaises(InfeasibleSchedule):
            solve(bad)

    def test_contiguous_bridge_vs_two_startups(self):
        # A={0}, B={2}，容量 3（足以装下桥接区间 0..2），窗口全开。
        # 启动贵：桥接读 0..2（3 块 + 1 启动 = 13）优于两次单读（2 块 + 2 启动 = 22）。
        expensive = Problem(
            tasks=[
                Task("A", frozenset({0}), deadline=2),
                Task("B", frozenset({2}), deadline=2),
            ],
            windows={},
            cache_capacity=3,
            block_cost=1.0,
            startup_cost=10.0,
            num_blocks=3,
        )
        s1 = solve(expensive)
        simulate(expensive, s1)
        self.assertEqual(s1.total_startups, 1)
        self.assertEqual(s1.total_blocks_read, 3)
        self.assertAlmostEqual(s1.total_cost, 13.0)

        # 块费贵：分两次单读（2*4 + 2*1 = 10）比桥接（3*4 + 1 = 13）便宜。
        cheap_start = Problem(
            tasks=[
                Task("A", frozenset({0}), deadline=2),
                Task("B", frozenset({2}), deadline=2),
            ],
            windows={},
            cache_capacity=3,
            block_cost=4.0,
            startup_cost=1.0,
            num_blocks=3,
        )
        s2 = solve(cheap_start)
        simulate(cheap_start, s2)
        self.assertEqual(s2.total_startups, 2)
        self.assertEqual(s2.total_blocks_read, 2)
        self.assertAlmostEqual(s2.total_cost, 10.0)

    def test_interleaved_tasks_with_deadline_pruning(self):
        # A 截止 2 且块 0 仅第 1 拍可读；B 截止 3，块 3 仅第 3 拍可读。
        problem = Problem(
            tasks=[
                Task("A", frozenset({0, 1}), deadline=2),
                Task("B", frozenset({2, 3}), deadline=3),
            ],
            windows={0: BlockWindow(1, 1), 3: BlockWindow(3, 3)},
            cache_capacity=2,
            block_cost=1.0,
            startup_cost=5.0,
            num_blocks=4,
        )
        schedule = solve(problem)
        simulate(problem, schedule)
        by_tick = {r.tick: r for r in schedule.records}
        self.assertIn(0, by_tick[1].blocks_read)
        self.assertIn(3, by_tick[3].blocks_read)
        self.assertEqual(by_tick[1].verified, ("A",))
        self.assertEqual(by_tick[3].verified, ("B",))
        self.assertEqual(schedule.total_startups, 2)

        # B 截止拍提前到 2，但块 3 第 3 拍才可读：无解。
        bad = Problem(
            tasks=[
                Task("A", frozenset({0, 1}), deadline=2),
                Task("B", frozenset({2, 3}), deadline=2),
            ],
            windows={0: BlockWindow(1, 1), 3: BlockWindow(3, 3)},
            cache_capacity=2,
            block_cost=1.0,
            startup_cost=5.0,
            num_blocks=4,
        )
        with self.assertRaises(InfeasibleSchedule):
            solve(bad)

    def test_object_to_segment_mapping_helper(self):
        object_blocks = {
            "obj-x": (0, 1),
            "obj-y": (1, 2, 3),
            "obj-z": [5],
        }
        tasks = tasks_from_objects(
            [
                ("scan-xy", ("obj-x", "obj-y"), 3),
                ("scan-z", ("obj-z",), 2),
            ],
            object_blocks,
        )
        self.assertEqual(tasks[0].blocks, frozenset({0, 1, 2, 3}))
        self.assertEqual(tasks[1].blocks, frozenset({5}))
        problem = Problem(
            tasks=tasks,
            windows={},
            cache_capacity=4,
            block_cost=2.0,
            startup_cost=3.0,
            num_blocks=6,
        )
        schedule = solve(problem)
        simulate(problem, schedule)
        names = {name for r in schedule.records for name in r.verified}
        self.assertEqual(names, {"scan-xy", "scan-z"})

    def test_infeasible_when_task_exceeds_cache(self):
        problem = Problem(
            tasks=[Task("A", frozenset({0, 1, 2}), deadline=2)],
            windows={},
            cache_capacity=2,
            block_cost=1.0,
            startup_cost=1.0,
            num_blocks=3,
        )
        with self.assertRaises(InfeasibleSchedule):
            solve(problem)

    def test_ten_task_capacity_scale(self):
        # 10 个任务，每个需要一对相邻块，截止拍依次为 1..10，容量 2。
        tasks = [
            Task(f"T{i}", frozenset({2 * i, 2 * i + 1}), deadline=i + 1)
            for i in range(10)
        ]
        problem = Problem(
            tasks=tasks,
            windows={},
            cache_capacity=2,
            block_cost=1.0,
            startup_cost=4.0,
            num_blocks=20,
        )
        schedule = solve(problem)
        simulate(problem, schedule)
        self.assertEqual(schedule.total_blocks_read, 20)
        self.assertEqual(schedule.total_startups, 10)
        self.assertAlmostEqual(schedule.total_cost, 60.0)
        # 每个任务都在自己的截止拍或之前完成；记录覆盖 10 拍。
        done_tick = {}
        for rec in schedule.records:
            for name in rec.verified:
                done_tick[name] = rec.tick
        self.assertEqual(len(done_tick), 10)
        for i, task in enumerate(tasks):
            self.assertLessEqual(done_tick[task.name], task.deadline)

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            Task("", frozenset({0}), deadline=1)
        with self.assertRaises(ValueError):
            Task("A", frozenset(), deadline=1)
        with self.assertRaises(ValueError):
            Task("A", frozenset({0}), deadline=0)
        with self.assertRaises(ValueError):
            BlockWindow(3, 2)
        with self.assertRaises(ValueError):
            Problem(
                tasks=[Task("A", frozenset({0}), 1), Task("B", frozenset({1}), 1)],
                windows={},
                cache_capacity=1,
                block_cost=-1.0,
                startup_cost=0.0,
                num_blocks=2,
            )
        with self.assertRaises(ValueError):
            Problem(
                tasks=[Task("same", frozenset({0}), 1), Task("same", frozenset({1}), 1)],
                windows={},
                cache_capacity=1,
                block_cost=1.0,
                startup_cost=0.0,
                num_blocks=2,
            )

    def test_zero_startup_cost_prefers_single_block_reads(self):
        # 启动免费、块费为正：最优是分三次单块读，而不是桥接多读。
        problem = Problem(
            tasks=[
                Task("A", frozenset({0}), deadline=3),
                Task("B", frozenset({2}), deadline=3),
            ],
            windows={},
            cache_capacity=1,
            block_cost=5.0,
            startup_cost=0.0,
            num_blocks=3,
        )
        schedule = solve(problem)
        simulate(problem, schedule)
        self.assertEqual(schedule.total_blocks_read, 2)
        self.assertEqual(schedule.total_startups, 2)
        self.assertAlmostEqual(schedule.total_cost, 10.0)
        for rec in schedule.records:
            if rec.read_interval is not None:
                self.assertEqual(rec.read_interval[0], rec.read_interval[1])


if __name__ == "__main__":
    unittest.main()
