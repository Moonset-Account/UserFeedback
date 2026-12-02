"""正常场景与题面关键示例的单元测试。

所有数据均为本地合成；每份见证都用独立的 verify_explanation 复核。
"""

import unittest

from privacy_admission import (
    FIRST,
    LAST,
    MIDDLE,
    MID_ENTRY,
    MID_EXIT,
    AdmissionProblem,
    Gate,
    KnownPairing,
    Leg,
    Pairing,
    evaluate_admission,
    find_connected_last_legs,
    transfer_is_feasible,
)
from privacy_admission.verifier import assert_valid, verify_explanation


def two_by_two_problem(threshold=2):
    legs = [
        Leg("A", FIRST, board_station="S", board_time=0,
            alight_station="H", alight_time=10),
        Leg("B", FIRST, board_station="S", board_time=1,
            alight_station="H", alight_time=11),
        Leg("C", LAST, board_station="H", board_time=20,
            alight_station="E", alight_time=30),
        Leg("D", LAST, board_station="H", board_time=21,
            alight_station="E", alight_time=31),
    ]
    gates = [Gate("g", "H", 5, 15, 2)]
    return AdmissionProblem(legs, gates, anonymity_threshold=threshold)


class TestBasicFlow(unittest.TestCase):
    def test_two_by_two_full_anonymity(self):
        problem = two_by_two_problem(threshold=2)
        report = evaluate_admission(problem)
        self.assertTrue(report.feasible)
        self.assertTrue(report.releasable)
        self.assertEqual(report.min_anonymity, 2)
        self.assertEqual(len(report.reports), 2)
        assert_valid(problem, report.base_explanation)

        for rep in report.reports:
            self.assertEqual(rep.anonymity_set_size, 2)
            self.assertEqual(set(rep.candidates), {"C", "D"})
            for witness in rep.candidates.values():
                assert_valid(problem, witness.explanation)
                chain = next(
                    c for c in witness.explanation.journeys
                    if c[0] == rep.first_leg)
                self.assertEqual(chain[0], rep.first_leg)
                self.assertEqual(chain[-1], witness.last_leg)

    def test_walk_window_boundaries(self):
        # gap 恰好等于下界与上界都应可行
        g = Gate("g", "H", 5, 10, 1)
        a = Leg("A", FIRST, board_station="S", board_time=0,
                alight_station="H", alight_time=10)
        b_low = Leg("B", LAST, board_station="H", board_time=15,
                    alight_station="E", alight_time=20)
        b_high = Leg("B", LAST, board_station="H", board_time=20,
                     alight_station="E", alight_time=20)
        b_out = Leg("B", LAST, board_station="H", board_time=21,
                    alight_station="E", alight_time=20)
        self.assertTrue(transfer_is_feasible(a, b_low, g))
        self.assertTrue(transfer_is_feasible(a, b_high, g))
        self.assertFalse(transfer_is_feasible(a, b_out, g))

    def test_station_mismatch_blocks_transfer(self):
        g = Gate("g", "H", 0, 100, 1)
        a = Leg("A", FIRST, board_station="S", board_time=0,
                alight_station="OTHER", alight_time=10)
        b = Leg("B", LAST, board_station="H", board_time=20,
                alight_station="E", alight_time=20)
        self.assertFalse(transfer_is_feasible(a, b, g))

    def test_find_connected_last_legs_api(self):
        problem = two_by_two_problem()
        rep = find_connected_last_legs(problem, "A")
        self.assertEqual(rep.first_leg, "A")
        self.assertEqual(set(rep.candidates), {"C", "D"})
        for witness in rep.candidates.values():
            assert_valid(problem, witness.explanation)


class TestTwoExitsDeadEnd(unittest.TestCase):
    """题面明确要求的示例：局部两条去路，其中一条让另一个人无车可接。"""

    def build(self):
        # 局部两条去路（A 在 g1 可接 B 或 C），其中选 B 会让 D 无车可接：
        #   g1 步行窗 [6,10]、确切人数 2；
        #   A 下车 t=10：可接 B(t=20 差10) 或 C(t=16 差6)；
        #   D 下车 t=14：只接 B(t=20 差6)，接 C(16) 差2 出窗。
        # A 一旦选 B，D 的唯一目标被占，又没有别的出口 -> 该选择进不了
        # 任何完整解释；可行解释里 A 必须选 C，B 留给 D，B 再经 g2 接 E。
        legs = [
            Leg("A", FIRST, board_station="X", board_time=0,
                alight_station="H1", alight_time=10),
            Leg("B", MIDDLE, board_station="H1", board_time=20,
                alight_station="H2", alight_time=40),
            Leg("C", LAST, board_station="H1", board_time=16,
                alight_station="Z", alight_time=50),
            Leg("D", FIRST, board_station="X", board_time=4,
                alight_station="H1", alight_time=14),
            Leg("E", LAST, board_station="H2", board_time=50,
                alight_station="Z", alight_time=60),
        ]
        gates = [
            Gate("g1", "H1", 6, 10, 2),
            Gate("g2", "H2", 5, 15, 1),
        ]
        return AdmissionProblem(legs, gates, anonymity_threshold=1)

    def test_dead_end_choice_is_eliminated(self):
        problem = self.build()
        report = evaluate_admission(problem)
        self.assertTrue(report.feasible)

        rep_a = next(r for r in report.reports if r.first_leg == "A")
        # A 局部可接 B 或 C，但选 B 会让 D 无车可接
        self.assertEqual(set(rep_a.candidates), {"C"})
        witness = rep_a.candidates["C"].explanation
        assert_valid(problem, witness)
        chain_a = next(c for c in witness.journeys if c[0] == "A")
        self.assertEqual(chain_a, ["A", "C"])
        chain_d = next(c for c in witness.journeys if c[0] == "D")
        self.assertEqual(chain_d, ["D", "B", "E"])

        rep_d = next(r for r in report.reports if r.first_leg == "D")
        self.assertEqual(set(rep_d.candidates), {"E"})

    def test_forcing_dead_end_is_infeasible(self):
        # 直接强制 A->B：g1 唯一名额被占，D 在 g1 已无合法换乘
        from privacy_admission.model import _solve

        problem = self.build()
        result, _ = _solve(problem, {("A", "g1", "B")})
        self.assertIsNone(result)

        # 强制可行配对 A->C 则成立
        result2, _net2 = _solve(problem, {("A", "g1", "C")})
        self.assertIsNotNone(result2)


if __name__ == "__main__":
    unittest.main()
