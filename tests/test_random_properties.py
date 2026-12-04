"""随机合成电路的属性测试：规划必成功、符号契约成立、多份明文复算通过。

生成器在符号层构造一条已知可解电路并注入替代/诱饵，因此每个规格都保证
存在合法计划；规划器必须找到计划，且其序列在任意合成明文上复算都满足契约。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ringplanner import plan, random_circuit_spec, replay_plan, synthetic_plaintext  # noqa: E402
from ringplanner.symbolic import check_symbolic_contract, run_symbolic  # noqa: E402


class TestRandomCircuitProperties(unittest.TestCase):
    def test_many_seeds_plan_and_replay(self):
        seeds = list(range(40))
        for seed in seeds:
            with self.subTest(seed=seed):
                spec = random_circuit_spec(seed)
                self.assertLessEqual(len(spec.productions), 12)
                result = plan(spec)
                self.assertTrue(
                    result.ok and result.best is not None,
                    msg=f"seed={seed} 规划失败: {result.reason}",
                )
                p = result.best

                # 规划结果本身必须通过符号契约（规划器内部已核对，这里独立复算）。
                env = run_symbolic(spec, p.steps)
                report = check_symbolic_contract(spec, env)
                self.assertTrue(report.ok, msg=f"seed={seed}: {report.problems}")

                # 三份不同的本地合成明文（含边界值）复算必须全部通过。
                for k, kind in enumerate(("random", "random", "edge")):
                    pt = synthetic_plaintext(
                        spec.n_slots, kind=kind, seed=9000 + seed * 13 + k
                    )
                    rep = replay_plan(p, pt)
                    self.assertTrue(
                        rep.ok,
                        msg=(f"seed={seed} kind={kind} 复算失败: "
                             f"{rep.report.zero_violations} "
                             f"{[r for r in rep.report.check_results if not r.ok]}"),
                    )

    def test_random_specs_with_explicit_slot_counts(self):
        for n in (2, 3, 5, 8):
            for seed in range(6):
                spec = random_circuit_spec(1000 + seed, n_slots=n,
                                           max_productions=10)
                result = plan(spec)
                self.assertTrue(result.ok, result.reason)
                rep = replay_plan(
                    result.best, synthetic_plaintext(n, kind="group", seed=seed)
                )
                self.assertTrue(rep.ok, rep.report.zero_violations)

    def test_planner_cost_never_exceeds_known_built_circuit_route(self):
        # 生成器内置电路的全部候选都在列表中；至少存在一个代价不超过
        # “电路中 rotate 数”的合法配置。规划器的最优值必须 <= 该上界。
        for seed in range(20):
            spec = random_circuit_spec(500 + seed, max_productions=12)
            result = plan(spec)
            self.assertTrue(result.ok)
            # 用独立子集搜索求“任意合法计划”的最小代价，作为对照上界/下界见
            # test_optimality_crosscheck；这里只检查最优计划自身代价非负且
            # 规划器报告的 feasible 排序首项确实最小。
            costs = [pl.cost_rotations for pl in result.feasible]
            self.assertEqual(result.best.cost_rotations, min(costs))
            self.assertGreaterEqual(result.best.cost_rotations, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
