"""内置三分区哈希规则的性质测试。"""

import unittest

from staticdir.hashing import make_tripartite_rule, splitmix64


class TripartiteRuleTest(unittest.TestCase):
    def test_three_vertices_distinct_and_in_range(self):
        for m in (3, 4, 7, 10, 100):
            rule = make_tripartite_rule(m)
            for seed in range(10):
                for i in range(50):
                    v0, v1, v2 = rule(f"k-{i}".encode(), seed)
                    self.assertTrue(0 <= v0 < m)
                    self.assertTrue(0 <= v1 < m)
                    self.assertTrue(0 <= v2 < m)
                    self.assertEqual(len({v0, v1, v2}), 3)

    def test_deterministic(self):
        rule = make_tripartite_rule(33)
        a = rule(b"stable-key", 9)
        b = rule(b"stable-key", 9)
        self.assertEqual(a, b)

    def test_seed_changes_output_usually(self):
        rule = make_tripartite_rule(60)
        outputs = {rule(b"key", seed) for seed in range(20)}
        self.assertGreater(len(outputs), 1)

    def test_partitions_cover_vertex_space(self):
        # m=10：分区大小应为 4,3,3，覆盖全部 10 个顶点。
        rule = make_tripartite_rule(10)
        seen: set[int] = set()
        for seed in range(8):
            for i in range(200):
                seen.update(rule(f"x{i}".encode(), seed))
        self.assertEqual(seen, set(range(10)))

    def test_too_few_vertices_rejected(self):
        with self.assertRaises(ValueError):
            make_tripartite_rule(2)

    def test_splitmix64_stays_in_64_bits(self):
        for x in (0, 1, 2**64 - 1, 0x9E3779B97F4A7C15):
            self.assertTrue(0 <= splitmix64(x) <= 2**64 - 1)


if __name__ == "__main__":
    unittest.main()
