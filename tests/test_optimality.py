"""最优性交叉验证：用独立的递归暴力枚举器核对 DP 求解器的最低成本。

暴力器与 ``scheduler.solve`` 不共享任何搜索逻辑，只在极小实例（块数/拍数/缓存
都很小）上运行，枚举每拍“淘汰子集 × 可读连续区间（含空转）”的完整动作树，
递归取最小成本，用于证明 DP 结果的最优性。全部为本地合成数据。
"""

from __future__ import annotations

import random
import unittest
from itertools import combinations

from scheduler import BlockWindow, Problem, Task, solve


def _all_subsets(values):
    items = tuple(sorted(values))
    for size in range(len(items) + 1):
        for combo in combinations(items, size):
            yield frozenset(combo)


def brute_force_optimal(problem: Problem):
    """递归枚举完整动作树，返回 (最低成本, 最少块次, 最少启动)；无解返回 None。"""
    tasks = list(problem.tasks)
    n = len(tasks)
    needed = [set(t.blocks) for t in tasks]
    deadlines = [t.deadline for t in tasks]
    cap = problem.cache_capacity
    horizon = max(deadlines)
    full = (1 << n) - 1
    best = [None]

    def intervals_at(tick):
        readable = [
            b
            for b in range(problem.num_blocks)
            if b not in problem.windows or problem.windows[b].contains(tick)
        ]
        out = [None]  # 空转
        i = 0
        while i < len(readable):
            j = i
            while j + 1 < len(readable) and readable[j + 1] == readable[j] + 1:
                j += 1
            for a in range(readable[i], readable[j] + 1):
                for b in range(a, min(readable[j], a + cap - 1) + 1):
                    out.append((a, b))
            i = j + 1
        return out

    def recurse(tick, cache, done, cost, blocks, starts):
        # 与 DP 相同的字典序目标：最低成本，其次最少块次，再其次最少启动。
        if best[0] is not None and (cost, blocks, starts) >= best[0]:
            return
        if tick > horizon:
            if done == full:
                cand = (cost, blocks, starts)
                if best[0] is None or cand < best[0]:
                    best[0] = cand
            return
        for evicted in _all_subsets(cache):
            kept = cache - evicted
            for interval in intervals_at(tick):
                if interval is None:
                    new_cache = kept
                    extra_cost, extra_blocks, extra_start = 0.0, 0, 0
                else:
                    lo, hi = interval
                    read = set(range(lo, hi + 1))
                    new_cache = kept | read
                    if len(new_cache) > cap:
                        continue
                    extra_blocks = hi - lo + 1
                    extra_start = 1
                    extra_cost = (
                        extra_blocks * problem.block_cost
                        + problem.startup_cost
                    )
                new_done = done
                for k in range(n):
                    if not (done & (1 << k)) and needed[k] <= new_cache:
                        new_done |= 1 << k
                # 截止拍违规剪枝。
                if any(deadlines[k] == tick and not (new_done & (1 << k)) for k in range(n)):
                    continue
                recurse(
                    tick + 1,
                    new_cache,
                    new_done,
                    cost + extra_cost,
                    blocks + extra_blocks,
                    starts + extra_start,
                )

    recurse(1, frozenset(), 0, 0.0, 0, 0)
    return best[0]


class OptimalityCrossCheckTest(unittest.TestCase):
    def _check(self, problem):
        expected = brute_force_optimal(problem)
        self.assertIsNotNone(expected, "暴力器认为该实例无解")
        schedule = solve(problem)
        self.assertAlmostEqual(schedule.total_cost, expected[0])
        self.assertEqual(schedule.total_blocks_read, expected[1])
        self.assertEqual(schedule.total_startups, expected[2])

    def test_cross_check_mixed_instances(self):
        instances = [
            Problem(
                tasks=[Task("A", frozenset({0, 1}), 2)],
                windows={}, cache_capacity=2,
                block_cost=1.0, startup_cost=3.0, num_blocks=2,
            ),
            Problem(
                tasks=[
                    Task("A", frozenset({0}), 2),
                    Task("B", frozenset({2}), 2),
                ],
                windows={}, cache_capacity=3,
                block_cost=2.0, startup_cost=7.0, num_blocks=3,
            ),
            Problem(
                tasks=[
                    Task("A", frozenset({0, 1}), 2),
                    Task("B", frozenset({1, 2}), 3),
                ],
                windows={1: BlockWindow(1, 3)},
                cache_capacity=2,
                block_cost=3.0, startup_cost=1.0, num_blocks=3,
            ),
            Problem(
                tasks=[
                    Task("A", frozenset({0, 1}), 2),
                    Task("C", frozenset({2, 3}), 3),
                    Task("B", frozenset({1, 2}), 4),
                ],
                windows={2: BlockWindow(3, 4), 3: BlockWindow(3, 3)},
                cache_capacity=2,
                block_cost=1.0, startup_cost=10.0, num_blocks=4,
            ),
            Problem(
                # 容量 1：每个任务只需一块，验证窗口/截止拍下的单块读取与空转。
                tasks=[
                    Task("A", frozenset({0}), 3),
                    Task("B", frozenset({1}), 3),
                ],
                windows={0: BlockWindow(1, 2)},
                cache_capacity=1,
                block_cost=4.0, startup_cost=0.5, num_blocks=2,
            ),
        ]
        for problem in instances:
            with self.subTest(tasks=len(problem.tasks), cap=problem.cache_capacity):
                self._check(problem)

    def test_cross_check_infeasible_agreement(self):
        # 窗口让唯一需要的块不可读：两个实现都应判无解。
        problem = Problem(
            tasks=[Task("A", frozenset({0, 1}), 2)],
            windows={1: BlockWindow(3, 3)},
            cache_capacity=2,
            block_cost=1.0, startup_cost=1.0, num_blocks=2,
        )
        self.assertIsNone(brute_force_optimal(problem))
        from scheduler import InfeasibleSchedule

        with self.assertRaises(InfeasibleSchedule):
            solve(problem)

    def test_cross_check_random_small_instances(self):
        # 固定种子的合成实例：全窗口 + 宽松截止拍保证可行，只比较最优目标值。
        rng = random.Random(20261207)
        checked = 0
        for _ in range(40):
            num_blocks = rng.randint(2, 4)
            cap = rng.randint(1, 2)
            n_tasks = rng.randint(1, 3)
            # 截止拍按任务序号拉开：保证即使容量为 1 也能逐拍完成，全部可行。
            tasks = []
            for k in range(n_tasks):
                size = rng.randint(1, cap)
                blocks = frozenset(rng.sample(range(num_blocks), size))
                tasks.append(Task(f"T{k}", blocks, deadline=k + 2))
            problem = Problem(
                tasks=tasks,
                windows={},
                cache_capacity=cap,
                block_cost=float(rng.randint(0, 5)),
                startup_cost=float(rng.randint(0, 8)),
                num_blocks=num_blocks,
            )
            expected = brute_force_optimal(problem)
            self.assertIsNotNone(expected)
            schedule = solve(problem)
            self.assertAlmostEqual(schedule.total_cost, expected[0])
            self.assertEqual(schedule.total_blocks_read, expected[1])
            self.assertEqual(schedule.total_startups, expected[2])
            checked += 1
        self.assertEqual(checked, 40)


if __name__ == "__main__":
    unittest.main()
