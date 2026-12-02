"""随机合成规格的属性交叉校验 + 题面规模上限边界测试。

对每个随机请求，测试用独立预言机（tests/oracle.py，独立枚举与逐行联接）
计算可行性与严格极值，再与库的结果逐项比对，并把库给出的端点样表展开后
用最朴素双层循环复核。
"""

import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from cardjoin import InfeasibleStatsError, analyze_join, composition_count  # noqa: E402
import fixtures  # noqa: E402
import oracle  # noqa: E402


class TestRandomCrossCheck(unittest.TestCase):
    SEEDS = range(40)

    def test_all_random_seeds_match_independent_oracle(self):
        feasible_seeds = 0
        filtered_feasible_seeds = 0
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                req = fixtures.random_request(seed)
                verdict = oracle.oracle_analyze(req)
                try:
                    result = analyze_join(req)
                except InfeasibleStatsError as exc:
                    # 库声明某侧不可行：预言机必须同意该侧确实无可行实例
                    if exc.side == "left":
                        self.assertFalse(
                            verdict["left_feasible"],
                            f"seed {seed}: 库称左不可行但预言机找到实例",
                        )
                    else:
                        self.assertFalse(
                            verdict["right_feasible"],
                            f"seed {seed}: 库称右不可行但预言机找到实例",
                        )
                    continue

                feasible_seeds += 1
                if req.left_filters or req.right_filters:
                    filtered_feasible_seeds += 1
                self.assertTrue(
                    verdict["left_feasible"], f"seed {seed}: 预言机称左不可行"
                )
                self.assertTrue(
                    verdict["right_feasible"], f"seed {seed}: 预言机称右不可行"
                )
                self.assertEqual(
                    result.left_solution_count, verdict["left_vector_count"],
                    f"seed {seed}: 左可行实例数不一致",
                )
                self.assertEqual(
                    result.right_solution_count, verdict["right_vector_count"],
                    f"seed {seed}: 右可行实例数不一致",
                )
                self.assertEqual(result.min_rows, verdict["min"],
                                 f"seed {seed}: min 不一致")
                self.assertEqual(result.max_rows, verdict["max"],
                                 f"seed {seed}: max 不一致")
                self.assertLessEqual(result.min_rows, result.max_rows)

                for endpoint in (result.minimum, result.maximum):
                    ok, marg, observed = oracle.sample_table_satisfies(
                        req.left, endpoint.left_sample
                    )
                    self.assertTrue(
                        ok, f"seed {seed}: 左端点样表违反 {marg}, 实际 {observed}"
                    )
                    ok, marg, observed = oracle.sample_table_satisfies(
                        req.right, endpoint.right_sample
                    )
                    self.assertTrue(
                        ok, f"seed {seed}: 右端点样表违反 {marg}, 实际 {observed}"
                    )
                    direct = oracle.endpoint_nested_join_count(req, endpoint)
                    self.assertEqual(
                        direct, endpoint.join_rows,
                        f"seed {seed}: 端点 {endpoint.kind} 朴素联接复核失败",
                    )
        print(
            f"\n[random-arbitrary] 40 seeds, both-feasible={feasible_seeds}, "
            f"feasible-with-filters={filtered_feasible_seeds}"
        )
        # 随机频数设计应同时覆盖可行与不可行两类；若全部可行也不算失败，
        # 但一致性生成器测试会专门保证可行交错场景的覆盖。
        self.assertGreaterEqual(feasible_seeds, 1)


class TestConsistentRandomCrossCheck(unittest.TestCase):
    SEEDS = range(30)

    def test_consistent_stats_always_feasible_and_match_oracle(self):
        filtered_count = 0
        null_flag_count = 0
        zero_marginal_count = 0
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                req = fixtures.random_consistent_request(seed)
                verdict = oracle.oracle_analyze(req)
                self.assertTrue(verdict["left_feasible"], f"seed {seed} 左应可行")
                self.assertTrue(verdict["right_feasible"], f"seed {seed} 右应可行")
                if req.left_filters or req.right_filters:
                    filtered_count += 1
                if any(req.join.null_equal):
                    null_flag_count += 1
                if any(m.count == 0 for t in (req.left, req.right) for m in t.marginals):
                    zero_marginal_count += 1

                result = analyze_join(req)
                self.assertEqual(result.min_rows, verdict["min"], f"seed {seed} min")
                self.assertEqual(result.max_rows, verdict["max"], f"seed {seed} max")
                self.assertLessEqual(result.min_rows, result.max_rows)

                for endpoint in (result.minimum, result.maximum):
                    ok, marg, observed = oracle.sample_table_satisfies(
                        req.left, endpoint.left_sample
                    )
                    self.assertTrue(ok, f"seed {seed} 左样表违反 {marg}={observed}")
                    ok, marg, observed = oracle.sample_table_satisfies(
                        req.right, endpoint.right_sample
                    )
                    self.assertTrue(ok, f"seed {seed} 右样表违反 {marg}={observed}")
                    direct = oracle.endpoint_nested_join_count(req, endpoint)
                    self.assertEqual(direct, endpoint.join_rows,
                                     f"seed {seed} 端点朴素复核失败")
        print(
            f"\n[random-consistent] 30 seeds, with-filters={filtered_count}, "
            f"with-null-equal-flags={null_flag_count}, "
            f"with-explicit-zero-marginals={zero_marginal_count}"
        )
        # 生成器随机组合应实际触达这些题面要素（概率上几乎必然，且断言留痕）
        self.assertGreaterEqual(filtered_count, 10)
        self.assertGreaterEqual(null_flag_count, 10)
        self.assertGreaterEqual(zero_marginal_count, 5)


class TestMaxProfileBoundary(unittest.TestCase):
    def test_profile_composition_upper_bound(self):
        # N=9, K=6 -> C(14, 5) = 2002
        self.assertEqual(composition_count(9, 6), 2002)

    def test_nine_rows_three_values_six_combos_matches_oracle(self):
        req = fixtures.max_profile_request()
        started = time.time()
        result = analyze_join(req)
        library_seconds = time.time() - started
        self.assertEqual(result.left_solution_count, 2002)
        self.assertEqual(result.right_solution_count, 2002)
        self.assertEqual(result.evaluated_signature_pairs, 2002 * 2002)
        self.assertEqual((result.min_rows, result.max_rows), (0, 81))

        # 端点样表仍是每侧 9 行的带重数表，过滤（本场景无）后朴素联接复核
        for endpoint in (result.minimum, result.maximum):
            self.assertEqual(len(endpoint.left_sample.expanded_rows()), 9)
            self.assertEqual(len(endpoint.right_sample.expanded_rows()), 9)
            direct = oracle.endpoint_nested_join_count(req, endpoint)
            self.assertEqual(direct, endpoint.join_rows)

        # 独立预言机对全部 2002x2002 个实例对做暴力配对
        started = time.time()
        verdict = oracle.oracle_analyze(req)
        oracle_seconds = time.time() - started
        self.assertTrue(verdict["left_feasible"] and verdict["right_feasible"])
        self.assertEqual(verdict["min"], 0)
        self.assertEqual(verdict["max"], 81)
        # 仅记录耗时作为实测证据（不做硬性超时断言，避免机器抖动导致误报）
        print(
            f"\n[max-profile] library={library_seconds:.2f}s "
            f"oracle={oracle_seconds:.2f}s pairs=4008004"
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
