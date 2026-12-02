"""确定性随机合成数据上的性质/对拍测试。

固定随机种子，保证可复现：

* 求解器最优耗时 == 代价上界 4 内独立暴力枚举的最小安全耗时
  （每个随机规格都含 cost=4 的全归白 reset，故最优值必有界）；
* 求解器返回序列通过独立复核，且对该序列诊断为“不可区分”；
* 对若干随机已采用擦屏词，``diagnose`` 的最短按键数 == 独立整屏向量
  乘积 BFS 预言机的结果。
"""

import os
import random
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
for path in (ROOT, TESTS_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

import eink_clear as ec  # noqa: E402
import synthetic as S  # noqa: E402
from helpers import brute_min_safe_cost, oracle_shortest_distinction  # noqa: E402

SEEDS = range(24)


class TestRandomSolverAgainstBruteForce(unittest.TestCase):
    def test_solver_matches_exhaustive_cost_enumeration(self) -> None:
        for seed in SEEDS:
            with self.subTest(seed=seed):
                problem = S.random_problem(seed)
                result = ec.find_clearance(problem)
                self.assertTrue(result.ok, msg=f"seed {seed} 应存在 reset 可行解")
                self.assertIsNotNone(result.cost)

                # 独立暴力（总代价 <=4）必须得到相同最优代价。
                brute_cost, optimal_words = brute_min_safe_cost(problem, cap=4)
                self.assertEqual(
                    result.cost,
                    brute_cost,
                    msg=(
                        f"seed {seed}: solver={result.cost} "
                        f"actions={result.actions}; brute={brute_cost} "
                        f"words={optimal_words[:5]}"
                    ),
                )
                self.assertGreaterEqual(len(optimal_words), 1)

                # 求解器序列经独立逐初态模拟复核安全。
                report = ec.evaluate_sequence(problem, result.actions)
                self.assertTrue(report.safe, msg=report.reasons)

                # 安全计划之后不存在任何可区分初态对。
                self.assertIsNone(
                    ec.diagnose(problem, result.actions),
                    msg=f"seed {seed}: 最优计划不应仍可诊断出差异",
                )

                # 题面规模约束：至多 3 组、每组至多 6 状态。
                self.assertLessEqual(len(problem.groups), 3)
                for group in problem.groups:
                    self.assertLessEqual(len(group.states), 6)


class TestRandomDiagnosisAgainstOracle(unittest.TestCase):
    def test_diagnosis_length_matches_full_vector_bfs(self) -> None:
        rng = random.Random(987654321)
        for seed in range(16):
            problem = S.random_problem(1000 + seed)
            command_names = problem.command_names
            # 每个规格取 3 个随机已采用动作串（长度 0..2）。
            adopted_words = [
                tuple(rng.choice(command_names) for _ in range(rng.randint(0, 2)))
                for _ in range(3)
            ]
            for adopted in adopted_words:
                with self.subTest(seed=seed, adopted=adopted):
                    distinction = ec.diagnose(problem, adopted)
                    oracle_length = oracle_shortest_distinction(problem, adopted)
                    if oracle_length is None:
                        self.assertIsNone(distinction)
                        continue
                    self.assertIsNotNone(distinction)
                    assert distinction is not None
                    self.assertEqual(
                        distinction.key_count,
                        oracle_length,
                        msg=(
                            f"seed {seed} adopted={adopted}: "
                            f"diag={distinction.keys} oracle={oracle_length}"
                        ),
                    )
                    # 返回的最短键词必须真的造成颜色向量差异。
                    report = ec.evaluate_sequence(problem, adopted)
                    ia = problem.initial_states.index(distinction.initial_a)
                    ib = problem.initial_states.index(distinction.initial_b)
                    post_a = report.final_states[ia]
                    post_b = report.final_states[ib]
                    group = problem.groups[distinction.group_index]
                    ta = ec.color_trace(
                        group, distinction.keys, post_a[distinction.group_index]
                    )
                    tb = ec.color_trace(
                        group, distinction.keys, post_b[distinction.group_index]
                    )
                    self.assertNotEqual(ta[-1], tb[-1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
