"""八段上限下的规模与性能测试（合成数据，离线）。"""

import random
import time
import unittest

from pseudonym_allocator import allocate

from tests._helpers import validate_solution


class TestEightParagraphScale(unittest.TestCase):
    def test_worst_case_branching_completes_fast(self):
        # 8 段 × 每段 4 人、无约束：分支空间最大的情形之一
        rows = [["A", "B", "C", "D"] for _ in range(8)]
        start = time.perf_counter()
        sol = allocate(rows)
        elapsed = time.perf_counter() - start
        self.assertTrue(sol.feasible)
        self.assertEqual(sol.total_cost, 0)
        self.assertLess(elapsed, 10.0)

    def test_dense_forbidden_pairs(self):
        rng = random.Random(7)
        rows = [["A", "B", "C", "D"] for _ in range(8)]
        forbidden = []
        for _ in range(12):
            p1, p2 = rng.sample(range(8), 2)
            a1 = rng.choice(rows[0])
            a2 = rng.choice(rows[0])
            forbidden.append(((p1, a1), (p2, a2)))
        start = time.perf_counter()
        sol = allocate(rows, forbidden_pairs=forbidden)
        elapsed = time.perf_counter() - start
        validate_solution(sol, rows, forbidden)
        self.assertLess(elapsed, 10.0)

    def test_interleaved_authors_across_eight_paragraphs(self):
        rng = random.Random(11)
        pool = ["A", "B", "C", "D", "E"]
        rows = [rng.sample(pool, rng.randint(1, 4)) for _ in range(8)]
        nodes = [(p, a) for p, row in enumerate(rows) for a in row]
        forbidden = []
        for _ in range(10):
            u, v = rng.sample(nodes, 2)
            if u[0] != v[0]:
                forbidden.append((u, v))
        start = time.perf_counter()
        sol = allocate(rows, forbidden_pairs=forbidden)
        elapsed = time.perf_counter() - start
        validate_solution(sol, rows, forbidden)
        self.assertLess(elapsed, 10.0)

    def test_known_links_chain_feasible(self):
        rows = [["A", "B", "C", "D"] for _ in range(8)]
        links = [((p, "A"), (p + 1, "B")) for p in range(7)]
        forbidden = [((0, "A"), (7, "C"))]
        start = time.perf_counter()
        sol = allocate(rows, forbidden_pairs=forbidden, known_links=links)
        elapsed = time.perf_counter() - start
        validate_solution(sol, rows, forbidden, links)
        self.assertLess(elapsed, 10.0)

    def test_known_links_chain_infeasible_diagnosis(self):
        rows = [["A", "B", "C", "D"] for _ in range(8)]
        links = [((p, "A"), (p + 1, "A")) for p in range(7)]
        forbidden = [((0, "A"), (7, "A"))]
        start = time.perf_counter()
        sol = allocate(rows, forbidden_pairs=forbidden, known_links=links)
        elapsed = time.perf_counter() - start
        self.assertFalse(sol.feasible)
        self.assertEqual(sol.conflict.paragraphs, tuple(range(8)))
        self.assertEqual(sol.conflict.forbidden_pair, ((0, "A"), (7, "A")))
        self.assertLess(elapsed, 10.0)


if __name__ == "__main__":
    unittest.main()
