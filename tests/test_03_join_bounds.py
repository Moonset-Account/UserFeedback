"""联接最小/最大基数、端点样表可达性与手工推导场景测试。"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from cardjoin import analyze_join, build_demo_request  # noqa: E402
import fixtures  # noqa: E402
import oracle  # noqa: E402


class TestExactJoin(unittest.TestCase):
    def test_forced_unique_tables_give_single_answer_and_samples(self):
        req = fixtures.exact_three_col_request()
        result = analyze_join(req)
        self.assertEqual((result.min_rows, result.max_rows), (1, 1))
        self.assertEqual(result.left_solution_count, 1)
        self.assertEqual(result.right_solution_count, 1)

        for endpoint in (result.minimum, result.maximum):
            # 样表重数之和等于总行数，且独立复核满足全部频数
            ok, marg, observed = oracle.sample_table_satisfies(
                req.left, endpoint.left_sample
            )
            self.assertTrue(ok, f"左样表不满足 {marg}: 实际 {observed}")
            ok, marg, observed = oracle.sample_table_satisfies(
                req.right, endpoint.right_sample
            )
            self.assertTrue(ok, f"右样表不满足 {marg}: 实际 {observed}")

            # 样表是完整实例；先应用请求的双侧过滤，再用朴素双层循环复核
            direct = oracle.endpoint_nested_join_count(req, endpoint)
            self.assertEqual(direct, endpoint.join_rows)
            self.assertEqual(endpoint.join_rows, result.min_rows)

        # 唯一匹配键就是 (A,x,p)
        keys = [g.key for g in result.minimum.groups]
        self.assertEqual(keys, [("A", "x", "p")])
        self.assertEqual(result.minimum.groups[0].result_count, 1)


class TestAmbiguousBounds(unittest.TestCase):
    def test_mirror_ambiguity_min_zero_max_square(self):
        req = fixtures.ambiguous_mirror_request(n=4)
        result = analyze_join(req)
        self.assertEqual(result.min_rows, 0)
        self.assertEqual(result.max_rows, 16)

        min_ep = result.minimum
        max_ep = result.maximum

        # 最小端点：两侧样表展开后用朴素联接必须为 0，且没有任何匹配组
        self.assertEqual(min_ep.groups, ())
        direct_min = oracle.nested_loop_join_count(
            min_ep.left_sample.row_dicts(),
            min_ep.right_sample.row_dicts(),
            req.join.left_columns, req.join.right_columns,
            req.join.null_equal,
        )
        self.assertEqual(direct_min, 0)

        # 最大端点：朴素联接必须为 16，且只有一个键组贡献 16
        direct_max = oracle.nested_loop_join_count(
            max_ep.left_sample.row_dicts(),
            max_ep.right_sample.row_dicts(),
            req.join.left_columns, req.join.right_columns,
            req.join.null_equal,
        )
        self.assertEqual(direct_max, 16)
        self.assertEqual(len(max_ep.groups), 1)
        self.assertEqual(max_ep.groups[0].result_count, 16)

        # 样表确实带重数且总规模不超过题面每侧 9 行
        for ep in (min_ep, max_ep):
            self.assertLessEqual(len(ep.left_sample.expanded_rows()), 9)
            self.assertLessEqual(len(ep.right_sample.expanded_rows()), 9)
            self.assertEqual(
                sum(r.multiplicity for r in ep.left_sample.rows),
                req.left.total_rows,
            )

    def test_oracle_agrees_on_ambiguous_scenario(self):
        req = fixtures.ambiguous_mirror_request(n=5)
        result = analyze_join(req)
        verdict = oracle.oracle_analyze(req)
        self.assertTrue(verdict["left_feasible"] and verdict["right_feasible"])
        self.assertEqual(result.min_rows, verdict["min"])
        self.assertEqual(result.max_rows, verdict["max"])
        self.assertEqual((result.min_rows, result.max_rows), (0, 25))


class TestHandDerivedDemo(unittest.TestCase):
    def test_demo_bounds_match_hand_calculation(self):
        req = build_demo_request()
        result = analyze_join(req)
        # 手工枚举 3x2 个可行参数组合得到的 6 个联接值:
        # 14,10,11,9,8,8 -> min 8 max 14
        self.assertEqual(result.left_solution_count, 3)
        self.assertEqual(result.right_solution_count, 2)
        self.assertEqual((result.min_rows, result.max_rows), (8, 14))
        self.assertEqual(result.evaluated_signature_pairs, 6)

        verdict = oracle.oracle_analyze(req)
        self.assertEqual((verdict["min"], verdict["max"]), (8, 14))

        for endpoint in (result.minimum, result.maximum):
            ok, marg, observed = oracle.sample_table_satisfies(
                req.left, endpoint.left_sample
            )
            self.assertTrue(ok, f"demo 左样表违反 {marg}: {observed}")
            ok, marg, observed = oracle.sample_table_satisfies(
                req.right, endpoint.right_sample
            )
            self.assertTrue(ok, f"demo 右样表违反 {marg}: {observed}")
            direct = oracle.endpoint_nested_join_count(req, endpoint)
            self.assertEqual(direct, endpoint.join_rows)

    def test_endpoint_samples_are_distinct_concrete_tables(self):
        result = analyze_join(build_demo_request())
        min_l = result.minimum.left_sample
        max_l = result.maximum.left_sample
        min_r = result.minimum.right_sample
        max_r = result.maximum.right_sample
        # 两端的左样表确实是不同的重数分配（m0=2 vs m0=0）
        min_l_vec = {r.values: r.multiplicity for r in min_l.rows}
        max_l_vec = {r.values: r.multiplicity for r in max_l.rows}
        self.assertNotEqual(min_l_vec, max_l_vec)
        # 每个样表至少有一行正重数
        self.assertTrue(all(r.multiplicity > 0 for r in min_l.rows))
        self.assertTrue(all(r.multiplicity > 0 for r in min_r.rows))
        self.assertTrue(all(r.multiplicity > 0 for r in max_l.rows))
        self.assertTrue(all(r.multiplicity > 0 for r in max_r.rows))


if __name__ == "__main__":
    unittest.main(verbosity=2)
