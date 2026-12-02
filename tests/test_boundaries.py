"""边界与交错场景：中途进出站、零人口、多口、旧批次与不可行草稿。"""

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
    ValidationError,
    evaluate_admission,
)
from privacy_admission.verifier import assert_valid, verify_explanation


class TestMidEntryExit(unittest.TestCase):
    def test_interleaved_entry_and_exit(self):
        # A 首段 -> B 中段 -> C 中途出站；D 中途进站 -> E 末段
        legs = [
            Leg("A", FIRST, board_station="S", board_time=0,
                alight_station="H", alight_time=10),
            Leg("B", MIDDLE, board_station="H", board_time=18,
                alight_station="H", alight_time=40),
            Leg("C", MID_EXIT, board_station="H", board_time=50,
                alight_station="Z", alight_time=60),
            Leg("D", MID_ENTRY, board_station="H", board_time=48,
                alight_station="H", alight_time=70),
            Leg("E", LAST, board_station="H", board_time=80,
                alight_station="Z", alight_time=90),
        ]
        gates = [
            Gate("g1", "H", 5, 12, 1),  # A->B
            Gate("g2", "H", 5, 12, 1),  # B->C
            Gate("g3", "H", 5, 12, 1),  # D->E
        ]
        problem = AdmissionProblem(legs, gates, anonymity_threshold=1)
        report = evaluate_admission(problem)
        self.assertTrue(report.feasible)
        assert_valid(problem, report.base_explanation)
        self.assertEqual(
            sorted(report.base_explanation.journeys),
            sorted([["A", "B", "C"], ["D", "E"]]))

        # 只有一个首段，匿名集大小为 1
        self.assertEqual(report.min_anonymity, 1)
        self.assertTrue(report.releasable)
        rep = report.reports[0]
        self.assertEqual(set(rep.candidates), {"C"})

    def test_mid_entry_has_no_predecessor(self):
        legs = [
            Leg("A", MID_ENTRY, board_station="H", board_time=0,
                alight_station="H", alight_time=10),
            Leg("B", LAST, board_station="H", board_time=18,
                alight_station="Z", alight_time=20),
        ]
        gates = [Gate("g", "H", 5, 12, 1)]
        problem = AdmissionProblem(legs, gates)
        report = evaluate_admission(problem)
        self.assertTrue(report.feasible)
        assert_valid(problem, report.base_explanation)
        # 无首段 -> 没有逐首段报告，但草稿仍可解释
        self.assertEqual(report.reports, [])
        self.assertEqual(report.min_anonymity, 0)
        # 阈值为 1 时没有首段匿名集可评估，不准发布
        self.assertFalse(report.releasable)


class TestHeadcounts(unittest.TestCase):
    def test_zero_headcount_gate_forbids_transfer(self):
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
        # 口存在但确切人数为 0：两段都不能在该口换乘，
        # 而首段没有别的终点 -> 不可行
        gates = [Gate("g", "H", 5, 15, 0)]
        problem = AdmissionProblem(legs, gates)
        report = evaluate_admission(problem)
        self.assertFalse(report.feasible)
        self.assertIsNone(report.base_explanation)

    def test_headcount_too_large_is_infeasible(self):
        legs = [
            Leg("A", FIRST, board_station="S", board_time=0,
                alight_station="H", alight_time=10),
            Leg("B", LAST, board_station="H", board_time=20,
                alight_station="E", alight_time=30),
        ]
        # 只有一对可行换乘，口人数却要 2
        gates = [Gate("g", "H", 5, 15, 2)]
        problem = AdmissionProblem(legs, gates)
        self.assertFalse(evaluate_admission(problem).feasible)

    def test_exact_headcount_respected_in_every_witness(self):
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
        problem = AdmissionProblem(legs, gates)
        report = evaluate_admission(problem)
        for rep in report.reports:
            for witness in rep.candidates.values():
                self.assertEqual(
                    len(witness.explanation.pairings), 2)
                assert_valid(problem, witness.explanation)


class TestKnownPairings(unittest.TestCase):
    def test_known_pairing_is_forced(self):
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
        known = [KnownPairing("A", "g", "C")]
        problem = AdmissionProblem(
            legs, gates, known_pairings=known, anonymity_threshold=1)
        report = evaluate_admission(problem)
        self.assertTrue(report.feasible)
        rep_a = next(r for r in report.reports if r.first_leg == "A")
        # 旧批次已固定 A->C，A 不能再连 D
        self.assertEqual(set(rep_a.candidates), {"C"})
        for witness in rep_a.candidates.values():
            assert_valid(problem, witness.explanation)
            self.assertIn(
                Pairing("A", "g", "C"),
                witness.explanation.pairings)

    def test_conflicting_known_pairing_rejected(self):
        legs = [
            Leg("A", FIRST, board_station="S", board_time=0,
                alight_station="H", alight_time=10),
            Leg("B", LAST, board_station="H", board_time=100,
                alight_station="E", alight_time=120),
        ]
        gates = [Gate("g", "H", 5, 15, 1)]
        # 时间窗内根本接不上
        known = [KnownPairing("A", "g", "B")]
        problem = AdmissionProblem(legs, gates, known_pairings=known)
        with self.assertRaises(ValidationError):
            evaluate_admission(problem)


class TestMultipleGatesAndChains(unittest.TestCase):
    def test_three_leg_chain_across_two_gates(self):
        legs = [
            Leg("A", FIRST, board_station="S", board_time=0,
                alight_station="H1", alight_time=10),
            Leg("B", MIDDLE, board_station="H1", board_time=20,
                alight_station="H2", alight_time=40),
            Leg("C", LAST, board_station="H2", board_time=50,
                alight_station="E", alight_time=60),
        ]
        gates = [
            Gate("g1", "H1", 5, 15, 1),
            Gate("g2", "H2", 5, 15, 1),
        ]
        problem = AdmissionProblem(legs, gates, anonymity_threshold=1)
        report = evaluate_admission(problem)
        self.assertTrue(report.feasible)
        assert_valid(problem, report.base_explanation)
        self.assertEqual(
            report.base_explanation.journeys, [["A", "B", "C"]])
        rep = report.reports[0]
        self.assertEqual(set(rep.candidates), {"C"})
        chain = rep.candidates["C"].explanation.journeys[0]
        self.assertEqual(chain, ["A", "B", "C"])

    def test_parallel_gates_different_windows(self):
        # 同一车站两个口，步行窗不同，分别承接不同换乘
        legs = [
            Leg("A", FIRST, board_station="S", board_time=0,
                alight_station="H", alight_time=10),
            Leg("B", FIRST, board_station="S", board_time=0,
                alight_station="H", alight_time=10),
            Leg("C", LAST, board_station="H", board_time=16,
                alight_station="E", alight_time=30),
            Leg("D", LAST, board_station="H", board_time=30,
                alight_station="E", alight_time=40),
        ]
        gates = [
            Gate("fast", "H", 5, 8, 1),    # 只能接 C
            Gate("slow", "H", 18, 22, 1),  # 只能接 D
        ]
        problem = AdmissionProblem(legs, gates, anonymity_threshold=1)
        report = evaluate_admission(problem)
        self.assertTrue(report.feasible)
        assert_valid(problem, report.base_explanation)
        gate_used = {
            p.gate_id for p in report.base_explanation.pairings}
        self.assertEqual(gate_used, {"fast", "slow"})


class TestAnonymityThreshold(unittest.TestCase):
    def test_threshold_blocks_unique_reidentification(self):
        # 两个首段分别在不同车站换乘，各自唯一接上一个末段，
        # 匿名集大小恒为 1 -> 阈值 2 下不准发布。
        legs = [
            Leg("A", FIRST, board_station="S", board_time=0,
                alight_station="H1", alight_time=10),
            Leg("B", FIRST, board_station="S", board_time=0,
                alight_station="H2", alight_time=10),
            Leg("C", LAST, board_station="H1", board_time=20,
                alight_station="E", alight_time=30),
            Leg("D", LAST, board_station="H2", board_time=20,
                alight_station="E", alight_time=31),
        ]
        gates = [
            Gate("g1", "H1", 5, 15, 1),
            Gate("g2", "H2", 5, 15, 1),
        ]
        problem = AdmissionProblem(legs, gates, anonymity_threshold=2)
        report = evaluate_admission(problem)
        self.assertTrue(report.feasible)
        self.assertEqual(report.min_anonymity, 1)
        self.assertFalse(report.releasable)
        for rep in report.reports:
            self.assertEqual(rep.anonymity_set_size, 1)
        rep_a = next(r for r in report.reports if r.first_leg == "A")
        self.assertEqual(set(rep_a.candidates), {"C"})
        rep_b = next(r for r in report.reports if r.first_leg == "B")
        self.assertEqual(set(rep_b.candidates), {"D"})

    def test_threshold_passes_when_met(self):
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
        problem = AdmissionProblem(legs, gates, anonymity_threshold=2)
        report = evaluate_admission(problem)
        self.assertTrue(report.releasable)


class TestValidation(unittest.TestCase):
    def test_duplicate_leg_id(self):
        legs = [
            Leg("A", FIRST, board_station="S", board_time=0,
                alight_station="H", alight_time=10),
            Leg("A", LAST, board_station="H", board_time=20,
                alight_station="E", alight_time=30),
        ]
        with self.assertRaises(ValidationError):
            evaluate_admission(AdmissionProblem(legs, []))

    def test_negative_headcount(self):
        gates = [Gate("g", "H", 0, 5, -1)]
        with self.assertRaises(ValidationError):
            evaluate_admission(AdmissionProblem([], gates))


if __name__ == "__main__":
    unittest.main()
