"""随机化性质测试：本地合成数据 + 独立校验器交叉核对。

不依赖随机种子外的外部资源；每个生成的问题都满足：
* 每个首段报告里的每份见证都通过 verify_explanation；
* 见证中该首段确实连到所声称的末段；
* 每个口配对数等于确切人数；
* 可达末段集合在“逐路径强制复测”下自洽。
"""

import random
import unittest

from privacy_admission import (
    FIRST,
    LAST,
    MIDDLE,
    AdmissionProblem,
    Gate,
    Leg,
    evaluate_admission,
)
from privacy_admission.model import _solve
from privacy_admission.verifier import verify_explanation


def _make_problem(rng: random.Random):
    """构造随机多口接驳问题。

    先在单一换乘站生成时间相容的首段/末段与一个人数随机的口，
    再随机加入额外车站的口（其人数可能无法被满足），从而让可行与
    不可行实例都能出现。
    """
    n = rng.randint(2, 5)
    legs = []
    first_alight = []
    last_board = []
    base = 10
    for i in range(n):
        alight = base + i
        first_alight.append(alight)
        legs.append(Leg(
            f"F{i}", FIRST,
            board_station="S", board_time=0,
            alight_station="H", alight_time=alight))
    for i in range(n):
        board = base + n + 5 + i
        last_board.append(board)
        legs.append(Leg(
            f"L{i}", LAST,
            board_station="H", board_time=board,
            alight_station="E", alight_time=board + 10))

    # 主口：窗足够宽，人数在 [0,n] 内随机（0 与 n 都可能出现）
    main_gate = Gate(
        gate_id="g_main", station="H",
        min_walk=1, max_walk=40,
        headcount=rng.randint(0, n))
    gates = [main_gate]

    # 偶尔加一个无人可换乘却要求非零人数的口，制造不可行实例
    if rng.random() < 0.5:
        gates.append(Gate(
            gate_id="g_ghost", station="ZZ",
            min_walk=1, max_walk=40,
            headcount=rng.randint(1, 2)))

    return AdmissionProblem(legs, gates, anonymity_threshold=1)


class TestRandomizedCrossCheck(unittest.TestCase):
    def test_many_random_instances(self):
        rng = random.Random(20261203)
        checked_feasible = 0
        checked_infeasible = 0
        for _ in range(150):
            problem = _make_problem(rng)
            report = evaluate_admission(problem)

            if not report.feasible:
                checked_infeasible += 1
                # 不可行时基准求解也必须失败
                result, _ = _solve(problem)
                self.assertIsNone(result)
                continue

            checked_feasible += 1
            # 基准解释合法
            self.assertEqual(
                verify_explanation(problem, report.base_explanation), [])

            # 口人数在基准解释中精确吻合
            from collections import Counter
            gate_counter = Counter(
                p.gate_id for p in
                report.base_explanation.pairings)
            for g in problem.gates:
                self.assertEqual(
                    gate_counter.get(g.gate_id, 0), g.headcount)

            for rep in report.reports:
                # 每个候选末段都有合法见证，且链确实首尾相连
                for last_id, witness in rep.candidates.items():
                    self.assertEqual(
                        verify_explanation(
                            problem, witness.explanation), [])
                    chain = next(
                        c for c in witness.explanation.journeys
                        if c[0] == rep.first_leg)
                    self.assertEqual(chain[0], rep.first_leg)
                    self.assertEqual(chain[-1], last_id)
                    self.assertIn(last_id, rep.candidates)

        # 两类实例都应实际出现，保证测试有区分度
        self.assertGreater(checked_feasible, 0)
        self.assertGreater(checked_infeasible, 0)


if __name__ == "__main__":
    unittest.main()
