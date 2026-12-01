import unittest

import _bootstrap  # noqa: F401

from auth_codebook.selector import maximum_safe_subset


def adj_from_pairs(n, pairs):
    adj = {i: set() for i in range(n)}
    for a, b in pairs:
        adj[a].add(b)
        adj[b].add(a)
    return adj


class TestMaximumSafeSubset(unittest.TestCase):
    def test_no_conflicts_selects_all(self):
        adj = adj_from_pairs(4, [])
        res = maximum_safe_subset(adj, [0, 0, 1, 1], {})
        self.assertTrue(res.feasible)
        self.assertEqual(res.chosen, (0, 1, 2, 3))

    def test_simple_conflict_picks_smaller_id(self):
        # 0-1 冲突，最大独立集大小 4（n=5），包含 0 而非 1
        adj = adj_from_pairs(5, [(0, 1)])
        res = maximum_safe_subset(adj, [0] * 5, {})
        self.assertEqual(len(res.chosen), 4)
        self.assertIn(0, res.chosen)
        self.assertNotIn(1, res.chosen)

    def test_tie_break_lexicographic_on_ids(self):
        # 两个大小相同的最大独立集 {0,2} 与 {1,2}（边 0-1, 0-? 构造）
        # 图：边 (0,1)、(1,2) -> 最大独立集 {0,2}（大小 2）唯一；
        # 改用三角形扩展制造并列：边 (0,1),(1,2),(2,3)
        # 最大独立集大小 2，候选有 {0,2},{0,3},{1,3}，字典序最小 {0,2}
        adj = adj_from_pairs(4, [(0, 1), (1, 2), (2, 3)])
        res = maximum_safe_subset(adj, [0, 0, 0, 0], {})
        self.assertEqual(res.chosen, (0, 2))

    def test_quota_forces_inclusion_of_class(self):
        # 0-1 冲突；类 A=[0,2]，类 B=[1,3]。配额 B>=1 时必须保留 1 或 3。
        adj = adj_from_pairs(4, [(0, 1)])
        classes = [0, 1, 0, 1]
        res = maximum_safe_subset(adj, classes, {1: 1})
        self.assertTrue(res.feasible)
        chosen = set(res.chosen)
        self.assertTrue(chosen & {1, 3})
        self.assertEqual(len(res.chosen), 3)

    def test_infeasible_quota_reported(self):
        # 类 A 的两个候选 0、1 互相冲突，却要求 A>=2
        adj = adj_from_pairs(3, [(0, 1)])
        classes = [0, 0, 1]
        res = maximum_safe_subset(adj, classes, {0: 2})
        self.assertFalse(res.feasible)
        self.assertEqual(res.quota_shortfall, {0: 1})
        # 不可行时仍返回最大独立集
        self.assertEqual(len(res.chosen), 2)

    def test_quota_pruning_still_finds_optimum(self):
        # 路径 0-1-2-3-4，无配额最大独立集 {0,2,4}
        adj = adj_from_pairs(5, [(0, 1), (1, 2), (2, 3), (3, 4)])
        res = maximum_safe_subset(adj, [0] * 5, {})
        self.assertEqual(res.chosen, (0, 2, 4))
        # 配额要求类（把 3 单独成类且 >=1）：必须纳入 3；
        # 3 与 2、4 相邻，含 3 的最大独立集大小为 2（如 {0,3}）。
        classes = [0, 0, 0, 1, 0]
        res2 = maximum_safe_subset(adj, classes, {1: 1})
        self.assertTrue(res2.feasible)
        self.assertIn(3, res2.chosen)
        self.assertEqual(len(res2.chosen), 2)

    def test_empty_input(self):
        res = maximum_safe_subset({}, [], {})
        self.assertEqual(res.chosen, ())
        self.assertTrue(res.feasible)

    def test_negative_quota_rejected(self):
        with self.assertRaises(ValueError):
            maximum_safe_subset(adj_from_pairs(1, []), [0], {0: -1})

    def test_brute_force_consistency_on_random_graphs(self):
        import itertools
        import random

        rng = random.Random(20261202)
        for trial in range(40):
            n = rng.randint(1, 10)
            edges = set()
            for a in range(n):
                for b in range(a + 1, n):
                    if rng.random() < 0.35:
                        edges.add((a, b))
            adj = adj_from_pairs(n, edges)
            classes = [rng.randint(0, 2) for _ in range(n)]
            quotas = {}
            for c in set(classes):
                if rng.random() < 0.5:
                    quotas[c] = rng.randint(0, 2)
            res = maximum_safe_subset(adj, classes, quotas)

            # 暴力枚举对照
            best = None
            best_feasible = False
            for mask in range(1 << n):
                members = [i for i in range(n) if mask & (1 << i)]
                if any(j in adj[i] for i in members for j in members):
                    continue
                counts = {}
                for i in members:
                    counts[classes[i]] = counts.get(classes[i], 0) + 1
                feasible = all(
                    counts.get(c, 0) >= q for c, q in quotas.items()
                )
                key = (feasible, len(members))
                if best is None or key > (
                    best_feasible,
                    len(best),
                ) or (
                    key == (best_feasible, len(best))
                    and tuple(members) < best
                ):
                    best = tuple(members)
                    best_feasible = feasible
            self.assertEqual(res.chosen, best, trial)
            self.assertEqual(res.feasible, best_feasible, trial)


if __name__ == "__main__":
    unittest.main()
