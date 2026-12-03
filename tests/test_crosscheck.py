"""随机 DAG 交叉验证与 10 节点规模测试。

参考实现刻意独立编写：用状态元组 + heapq 重新枚举全部转移做 Dijkstra，
不依赖生产代码的打包状态或转移函数，仅共享数据模型与回放核验。
"""

import heapq
import random
import time
import unittest

from batch_planner import (
    ABSENT,
    BOTH,
    DISK,
    MEMORY,
    Graph,
    Node,
    plan,
    replay_plan,
)
from batch_planner import GOAL_RESIDENT, GOAL_WRITTEN


def random_dag(rng, n):
    """生成一个 n 节点的随机 DAG，父节点只允许指向更早的节点。"""
    nodes = []
    for i in range(n):
        name = f"n{i}"
        earlier = [f"n{j}" for j in range(i)]
        parents = tuple(p for p in earlier if rng.random() < 0.4)
        nodes.append(
            Node(
                name=name,
                size=rng.randint(1, 5),
                exec_cost=rng.randint(0, 8),
                write_cost=rng.randint(0, 6),
                read_cost=rng.randint(0, 6),
                parents=parents,
            )
        )
    return Graph(nodes)


def reference_optimal_cost(graph, memory_limit, outputs, goal):
    """独立参考 Dijkstra：状态为各节点状态的元组，返回最优代价或 None。"""
    names = graph.node_names
    index = {name: i for i, name in enumerate(names)}
    relevant = graph.ancestors_of(outputs)
    sizes = [graph[name].size for name in names]

    def resident_of(state):
        return sum(
            sizes[i]
            for i, st in enumerate(state)
            if st in (MEMORY, BOTH)
        )

    def is_goal(state):
        for name in outputs:
            st = state[index[name]]
            if goal == GOAL_RESIDENT and st not in (MEMORY, BOTH):
                return False
            if goal == GOAL_WRITTEN and st not in (DISK, BOTH):
                return False
        return True

    start = tuple([ABSENT] * len(names))
    dist = {start: 0.0}
    heap = [(0.0, start)]

    while heap:
        cur, state = heapq.heappop(heap)
        if cur != dist[state]:
            continue
        if is_goal(state):
            return cur
        resident = resident_of(state)
        for i, name in enumerate(names):
            if name not in relevant:
                continue
            node = graph[name]
            st = state[i]
            transitions = []
            if st == ABSENT:
                if all(
                    state[index[p]] in (MEMORY, BOTH)
                    for p in node.parents
                ) and resident + node.size <= memory_limit + 1e-9:
                    new = list(state)
                    new[i] = MEMORY
                    transitions.append((tuple(new), node.exec_cost))
            elif st == MEMORY:
                new = list(state)
                new[i] = BOTH
                transitions.append((tuple(new), node.write_cost))
                new2 = list(state)
                new2[i] = ABSENT
                transitions.append((tuple(new2), 0.0))
            elif st == DISK:
                if resident + node.size <= memory_limit + 1e-9:
                    new = list(state)
                    new[i] = BOTH
                    transitions.append((tuple(new), node.read_cost))
            elif st == BOTH:
                new = list(state)
                new[i] = DISK
                transitions.append((tuple(new), 0.0))
            for new_state, cost in transitions:
                nd = cur + cost
                if nd < dist.get(new_state, float("inf")) - 1e-12:
                    dist[new_state] = nd
                    heapq.heappush(heap, (nd, new_state))
    return None


class TestCrossCheckReference(unittest.TestCase):
    def test_planner_matches_independent_dijkstra(self):
        rng = random.Random(20261204)
        checked = 0
        for _ in range(60):
            n = rng.randint(2, 6)
            graph = random_dag(rng, n)
            names = graph.node_names
            # 随机内存上限：从最紧（单个节点大小）到充裕。
            max_size = sum(graph[name].size for name in names)
            memory_limit = rng.randint(1, int(max_size) + 2)
            k = rng.randint(1, n)
            outputs = tuple(rng.sample(names, k))
            goal = rng.choice((GOAL_RESIDENT, GOAL_WRITTEN))

            result = plan(graph, memory_limit, outputs=outputs, goal=goal)
            reference = reference_optimal_cost(
                graph, memory_limit, outputs, goal
            )
            if reference is None:
                self.assertFalse(result.feasible,
                                 f"参考实现判定不可行但规划器可行: {outputs}")
                continue
            self.assertTrue(result.feasible, result.reason)
            self.assertAlmostEqual(result.total_cost, reference, places=9)
            # 规划产物必须通过回放核验。
            records = replay_plan(
                graph, memory_limit, result.actions,
                outputs=outputs, goal=goal,
            )
            self.assertAlmostEqual(
                records[-1].cumulative_cost, reference, places=9
            )
            checked += 1
        self.assertGreater(checked, 20)  # 确保确实覆盖了大量可行场景

    def test_deterministic_tie_breaking(self):
        rng = random.Random(7)
        graph = random_dag(rng, 5)
        first = plan(graph, 100)
        for _ in range(5):
            again = plan(graph, 100)
            self.assertEqual(first.actions, again.actions)
            self.assertEqual(first.total_cost, again.total_cost)


class TestTenNodeScale(unittest.TestCase):
    def test_ten_node_dense_dag_runs_quickly(self):
        rng = random.Random(99)
        nodes = []
        for i in range(10):
            parents = tuple(
                f"n{j}" for j in range(i) if rng.random() < 0.35
            )
            nodes.append(
                Node(f"n{i}", size=rng.randint(1, 4),
                     exec_cost=rng.randint(1, 9),
                     write_cost=rng.randint(0, 5),
                     read_cost=rng.randint(0, 5),
                     parents=parents)
            )
        graph = Graph(nodes)
        begin = time.perf_counter()
        result = plan(graph, memory_limit=15,
                      outputs=("n9",), goal=GOAL_WRITTEN)
        elapsed = time.perf_counter() - begin
        self.assertTrue(result.feasible, result.reason)
        self.assertLess(elapsed, 30.0)
        # 回放核验且全部步骤在上限内。
        self.assertTrue(all(r.within_limit for r in result.replay))
        # 与参考实现对账（10 节点参考实现仍可在测试时限内完成）。
        reference = reference_optimal_cost(
            graph, 15, ("n9",), GOAL_WRITTEN
        )
        self.assertAlmostEqual(result.total_cost, reference, places=9)

    def test_ten_node_full_state_space_resident_goal(self):
        # 宽图：多个独立根 + 汇聚，resident 目标迫使规划器安排释放顺序。
        nodes = [
            Node("root", size=2, exec_cost=3, write_cost=2, read_cost=2),
        ]
        for i in range(8):
            nodes.append(
                Node(f"mid{i}", size=1, exec_cost=1, write_cost=1,
                     read_cost=1, parents=("root",))
            )
        nodes.append(
            Node("sink", size=2, exec_cost=4, write_cost=2, read_cost=2,
                 parents=tuple(f"mid{i}" for i in range(8)))
        )
        graph = Graph(nodes)
        self.assertEqual(len(graph), 10)
        begin = time.perf_counter()
        result = plan(graph, memory_limit=12, outputs=("sink",),
                      goal=GOAL_RESIDENT)
        elapsed = time.perf_counter() - begin
        self.assertLess(elapsed, 30.0)
        self.assertTrue(result.feasible, result.reason)
        self.assertTrue(all(r.within_limit for r in result.replay))
        # sink 计算需要 8 个 mid（各 1）+ sink(2) = 10，上限 12 可行。
        sink_step = next(
            r for r in result.replay if r.action.node == "sink"
        )
        self.assertLessEqual(sink_step.peak_resident, 12.0 + 1e-9)


if __name__ == "__main__":
    unittest.main()
