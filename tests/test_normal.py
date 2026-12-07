"""正常场景与交错情况的合成测试。"""

import time
import unittest

from pseudonym_allocator import allocate

from tests._helpers import assert_optimal, validate_solution


class TestNormalScenarios(unittest.TestCase):
    def test_01_single_paragraph_unique_names(self):
        # 单段：异人异名，无边界、零成本
        sol = allocate([["A", "B", "C"]])
        validate_solution(sol, [["A", "B", "C"]])
        self.assertEqual(sol.total_cost, 0)
        self.assertEqual(sol.changes, [])
        self.assertEqual(len(set(sol.names_by_paragraph[0])), 3)

    def test_02_keep_all_when_no_constraint(self):
        # 两段同一组作者、无禁止对：全程沿用，零成本
        paragraphs = [["A", "B"], ["A", "B"]]
        sol = assert_optimal(paragraphs)
        self.assertEqual(sol.total_cost, 0)
        self.assertEqual(
            sol.assignment[(0, "A")], sol.assignment[(1, "A")]
        )
        self.assertEqual(
            sol.assignment[(0, "B")], sol.assignment[(1, "B")]
        )

    def test_03_forbidden_pair_forces_one_rename(self):
        # 禁止 (0,A)-(1,A)：A 或 B 中恰有一人换名，成本 1
        paragraphs = [["A", "B"], ["A", "B"]]
        forbidden = [((0, "A"), (1, "A"))]
        sol = assert_optimal(paragraphs, forbidden_pairs=forbidden)
        self.assertEqual(sol.total_cost, 1)
        # 明确：A 两段化名不同
        self.assertNotEqual(
            sol.assignment[(0, "A")], sol.assignment[(1, "A")]
        )
        self.assertEqual(len(sol.changes), 1)
        self.assertEqual(sol.changes[0].paragraph, 1)

    def test_04_transitive_via_shared_name(self):
        # 三段：禁止 (0,A)-(2,A)；若全程沿用则借同名传递关联，
        # 至少需要一次换名切断链。最优成本 1。
        paragraphs = [["A", "B"], ["A", "B"], ["A", "B"]]
        forbidden = [((0, "A"), (2, "A"))]
        sol = assert_optimal(paragraphs, forbidden_pairs=forbidden)
        self.assertEqual(sol.total_cost, 1)
        # 复核：化名相同的出现链不会把禁止两端接起来（helper 已用并查集验证）

    def test_05_within_paragraph_distinctness_interleaves_choices(self):
        # 段 1 中 A、B 只能各选一个名字；错误沿用顺序会撞名，
        # 分配器仍须找到成本 1 的交错方案。
        paragraphs = [["A", "B"], ["A", "B"]]
        forbidden = [
            ((0, "A"), (1, "A")),
            ((0, "B"), (1, "B")),
        ]
        sol = assert_optimal(paragraphs, forbidden_pairs=forbidden)
        self.assertEqual(sol.total_cost, 2)
        p1_names = sol.names_by_paragraph[1]
        self.assertEqual(len(set(p1_names)), 2)

    def test_06_alternating_authors_no_overlap_zero_cost(self):
        # 相邻段作者不重叠：没有“同一作者的边界换名”，成本恒为 0，
        # 即便禁止对要求新名字也不产生校对成本。
        paragraphs = [["A", "C"], ["B", "D"], ["A", "C"]]
        forbidden = [((0, "A"), (2, "A"))]
        sol = assert_optimal(paragraphs, forbidden_pairs=forbidden)
        self.assertEqual(sol.total_cost, 0)

    def test_07_single_author_repeats_zero_cost_boundary(self):
        paragraphs = [["A"], ["A"], ["A"], ["A"]]
        forbidden = [((0, "A"), (3, "A"))]
        sol = assert_optimal(
            paragraphs, forbidden_pairs=forbidden, change_cost=0
        )
        self.assertEqual(sol.total_cost, 0)

    def test_08_weighted_boundary_picks_cheap_cut(self):
        # 边界 1 成本 5、边界 2 成本 2：在便宜的边界 2 换名
        paragraphs = [["A", "B"], ["A", "B"], ["A", "B"]]
        forbidden = [((0, "A"), (2, "A"))]
        sol = assert_optimal(
            paragraphs, forbidden_pairs=forbidden, change_cost=[5, 2]
        )
        self.assertEqual(sol.total_cost, 2)
        self.assertEqual(sol.changes[0].paragraph, 2)
        self.assertEqual(sol.changes[0].cost, 2)

    def test_09_mapping_style_costs(self):
        paragraphs = [["A"], ["A"], ["A"]]
        forbidden = [((0, "A"), (2, "A"))]
        # 映射必须覆盖全部边界（1、2）；便宜的边界 2 被选中
        sol_map = allocate(
            paragraphs,
            forbidden_pairs=forbidden,
            change_cost={1: 5, 2: 3},
        )
        validate_solution(
            sol_map, paragraphs, forbidden, change_cost=[5, 3]
        )
        self.assertEqual(sol_map.total_cost, 3)
        self.assertEqual(sol_map.changes[0].paragraph, 2)

    def test_10_partial_overlap_authors(self):
        # 交错进出：B 只在中间段出现，A、C 跨三段
        paragraphs = [["A", "C"], ["A", "B", "C"], ["A", "C"]]
        forbidden = [
            ((0, "A"), (1, "A")),
            ((1, "C"), (2, "C")),
        ]
        sol = assert_optimal(paragraphs, forbidden_pairs=forbidden)
        # B 没有“上一段的自己”，其化名不产生换名成本
        b_names = [sol.assignment[(1, "B")]]
        self.assertEqual(len(b_names), 1)
        self.assertGreaterEqual(sol.total_cost, 2)

    def test_11_eight_paragraph_performance_and_optimal(self):
        # 题面上限：8 段、每段 3 名作者，带多条禁止对，快速求最优
        paragraphs = [["A", "B", "C"] for _ in range(8)]
        forbidden = [
            ((0, "A"), (3, "A")),
            ((2, "B"), (5, "B")),
            ((4, "C"), (7, "C")),
            ((1, "A"), (6, "C")),
        ]
        start = time.perf_counter()
        sol = allocate(paragraphs, forbidden_pairs=forbidden)
        elapsed = time.perf_counter() - start
        validate_solution(sol, paragraphs, forbidden)
        self.assertLess(elapsed, 5.0, f"8 段搜索耗时 {elapsed:.2f}s 过长")
        # 每个禁止对至少要求切断一次；三个独立 A/B/C 链各至少一次
        self.assertGreaterEqual(sol.total_cost, 3)

    def test_12_custom_name_prefix_and_rendering(self):
        sol = allocate([["x", "y"], ["x"]], name_prefix="审稿人")
        self.assertTrue(
            all(v.startswith("审稿人") for v in sol.assignment.values())
        )
        self.assertEqual(
            sol.assignment[(0, "x")], sol.assignment[(1, "x")]
        )


if __name__ == "__main__":
    unittest.main()
