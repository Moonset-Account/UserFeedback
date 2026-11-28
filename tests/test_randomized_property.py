import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dr_diag.model import Check, Result, make_problem
from dr_diag.planner import plan
from dr_diag.replay import list_branches

try:  # 包路径调用
    from .brute_force import brute_force_worst_cost
except ImportError:  # 发现式调用：python3 -m unittest discover -s tests
    from brute_force import brute_force_worst_cost


VALUES = [Result.OK, Result.BAD, Result.UNKNOWN]


def random_problem(rng, n_scenarios, n_checks):
    """生成带随机耗时、随机并行边与随机 DAG 前置关系的合成问题。"""

    check_ids = [f"c{i}" for i in range(n_checks)]
    checks = []
    # 随机 DAG：只允许指向更早建立的检查，天然无环。
    for idx, cid in enumerate(check_ids):
        requires = frozenset(
            dep for dep in check_ids[:idx] if rng.random() < 0.3
        )
        checks.append(
            Check(cid, duration=rng.randint(1, 8), requires=requires)
        )
    # 随机对称并行边（前置约束与并行关系独立，由规划器共同处理）。
    parallel = {cid: set() for cid in check_ids}
    for i, cid in enumerate(check_ids):
        for other in check_ids[i + 1:]:
            if rng.random() < 0.35:
                parallel[cid].add(other)
                parallel[other].add(cid)
    checks = [
        Check(
            cid,
            duration=check.duration,
            requires=check.requires,
            parallel_with=frozenset(parallel[cid]),
        )
        for cid, check in zip(check_ids, checks)
    ]

    scenarios = [f"s{i}" for i in range(n_scenarios)]
    results = {
        scenario: {
            cid: VALUES[rng.randrange(len(VALUES))] for cid in check_ids
        }
        for scenario in scenarios
    }
    return make_problem(scenarios, checks, results)


class RandomizedPropertyTest(unittest.TestCase):
    def test_random_problems_match_brute_force(self):
        rng = random.Random(20261129)
        trials = 40
        for trial in range(trials):
            problem = random_problem(
                rng,
                n_scenarios=rng.randint(2, 6),
                n_checks=rng.randint(2, 5),
            )
            root = plan(problem)
            expected = brute_force_worst_cost(problem)
            self.assertAlmostEqual(
                root.worst_remaining_cost,
                expected,
                msg=f"试验 {trial} 的最坏耗时与暴力参考不一致",
            )

            # 每条根到叶分支：候选覆盖完整、互不相交、累计耗时不超最坏值。
            branches = list_branches(root)
            covered = set()
            for branch in branches:
                self.assertTrue(covered.isdisjoint(branch.remaining_candidates))
                covered.update(branch.remaining_candidates)
                self.assertLessEqual(
                    branch.cumulative_cost, root.worst_remaining_cost + 1e-9
                )
            self.assertEqual(covered, problem.scenario_ids)

            # 歧义叶子的候选必须在该路径已执行的检查上结果完全相同
            # （未解锁/未执行的检查不能用于该路径，不参与判断）。
            for branch in branches:
                if branch.status != "ambiguous":
                    continue
                group = branch.terminal.ambiguous_candidates
                self.assertGreaterEqual(len(group), 2)
                executed = {obs.check_id for obs in branch.observations}
                for cid in executed:
                    signatures = {
                        problem.result_of(scenario, cid) for scenario in group
                    }
                    self.assertEqual(len(signatures), 1)

    def test_random_plans_are_deterministic(self):
        rng = random.Random(424242)
        problem = random_problem(rng, n_scenarios=5, n_checks=4)
        self.assertEqual(plan(problem).to_dict(), plan(problem).to_dict())


if __name__ == "__main__":
    unittest.main()
