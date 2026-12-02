"""随机图上与独立参考实现的全面对照。"""

import random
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
from helpers import (
    assert_matches_reference,
    assert_solution_valid,
    reference_classify,
)


def random_graph(rng: random.Random, n: int):
    vertices = list(range(n))
    edges = []
    edge_seq = 0
    for u in vertices:
        for v in vertices:
            if rng.random() < 0.35:
                # 权重覆盖负值、零和正值；偶尔造负环。
                w = rng.randint(-4, 6)
                edges.append(Edge(f"e{edge_seq}", u, v, w))
                edge_seq += 1
    if not any(e.src == 0 for e in edges) and n > 1:
        edges.append(Edge(f"e{edge_seq}", 0, rng.randrange(1, n), rng.randint(-2, 3)))
    return Graph(vertices, edges)


class TestRandomized(unittest.TestCase):
    def test_many_random_graphs(self):
        rng = random.Random(20261203)
        for trial in range(60):
            n = rng.randint(1, 7)
            g = random_graph(rng, n)
            num_parts = rng.randint(1, n)
            pm = PartitionMap.balanced(g.vertices, num_parts)
            source = rng.choice(g.vertices)

            pol = ScriptedArrivalPolicy(
                key=lambda m: (m.value, m.sender, m.via_edge),
                duplicates=lambda r, s, v: rng.choice([0, 0, 0, 1, 2]),
            )
            sol = solve(g, pm, source, pol)
            assert_solution_valid(g, source, sol)
            assert_matches_reference(g, source, sol)

            # 参考解中的全部三类都应在这 60 次随机中至少出现一次，
            # 避免测试只覆盖了平凡情形（在循环外另行统计断言）。
            kinds = set(sol.kinds().values())
            self.assertTrue(kinds <= {"finite", "unreachable", "unbounded"})

    def test_coverage_of_all_three_kinds(self):
        rng = random.Random(424242)
        seen = set()
        for _ in range(200):
            g = random_graph(rng, rng.randint(2, 7))
            pm = PartitionMap.balanced(g.vertices, rng.randint(1, len(g)))
            source = rng.choice(g.vertices)
            sol = solve(g, pm, source)
            seen.update(sol.kinds().values())
            if seen == {"finite", "unreachable", "unbounded"}:
                break
        self.assertEqual(seen, {"finite", "unreachable", "unbounded"})

    def test_random_graphs_with_resharding(self):
        rng = random.Random(99)
        for _ in range(25):
            n = rng.randint(2, 7)
            g = random_graph(rng, n)
            layouts = [
                PartitionMap.balanced(g.vertices, 1),
                PartitionMap.balanced(g.vertices, n),
                PartitionMap.balanced(g.vertices, max(1, n // 2)),
            ]
            eng = Engine(g, layouts[0], rng.choice(g.vertices))
            i = 0
            while not eng.idle and eng.superstep < len(g) + 1:
                eng.step()
                if not eng.idle and eng.superstep < len(g) + 1:
                    eng = eng.reshard(layouts[i % len(layouts)])
                    i += 1
            sol = classify(eng)
            assert_solution_valid(g, eng.source, sol)
            assert_matches_reference(g, eng.source, sol)

    def test_reference_seed_closure_matches_engine(self):
        rng = random.Random(7)
        for _ in range(30):
            g = random_graph(rng, rng.randint(2, 7))
            pm = PartitionMap.balanced(g.vertices, 2)
            source = rng.choice(g.vertices)
            ref = reference_classify(g, source)
            sol = solve(g, pm, source)
            for v in g.vertices:
                self.assertEqual(sol.result_of(v).kind, ref[v][0])


if __name__ == "__main__":
    unittest.main()
