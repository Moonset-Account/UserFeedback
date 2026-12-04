"""只测一个版本的机器同样参与，以及无法区分版本差时如实给范围。"""

import unittest

from benchmark_compare import (
    BenchmarkModel,
    Candidate,
    InfeasibleObservationsError,
    Observation,
)

from tests._helpers import (
    assert_witness_valid,
    brute_force_feasible_d,
    feasible_d_via_constraints,
)



class SingleVersionAndNonIdentifiableTest(unittest.TestCase):
    def test_single_version_machine_participates(self):
        """m3 只测基线版本：它约束基线/偏移，但不直接观测 d。"""
        model = BenchmarkModel(
            ["m1", "m2", "m3"], ["r1", "r2"], 0, 100, 0, 20, -50, 50
        )
        observations = [
            Observation("m1", "r1", 90, treatment=False),
            Observation("m1", "r1", 94, err_low=1, err_high=1, treatment=True),
            Observation("m2", "r2", 80, treatment=False),
            Observation("m2", "r2", 84, err_low=1, err_high=1, treatment=True),
            # m3 只测 A，落在 r1，提供额外的同轮基线约束
            Observation("m3", "r1", 70, treatment=False),
        ]
        result = model.analyze(observations)
        # m3 不改变 d 的夹逼（仍由 m1/m2 决定 [3,5]），但配置必须容纳它
        self.assertEqual((result.diff_min, result.diff_max), (3, 5))
        for witness in (result.low_witness, result.high_witness):
            assert_witness_valid(self, model, witness, observations)
            self.assertEqual(
                witness.timing("m3", "r1", False),
                witness.baselines["m3"] - witness.offsets["r1"],
            )
        feasible_d = feasible_d_via_constraints(model, observations)
        self.assertEqual(feasible_d, [3, 4, 5])

    def test_disconnected_machine_cannot_identify_diff(self):
        """两台机器的测量完全不共享轮次时，d 无法被区分，如实返回全范围。"""
        model = BenchmarkModel(
            ["m1", "m2"], ["r1", "r2"], 0, 100, 0, 20, -50, 50
        )
        observations = [
            # 组件 1 只测实验版本，组件 2 只测基线版本：
            # 两个组件都无法单独看到 A/B 差，d 完全不可区分。
            Observation("m1", "r1", 60, treatment=True),
            Observation("m2", "r2", 50, treatment=False),
        ]
        result = model.analyze(observations)
        self.assertFalse(result.identifiable)
        # 两个组件没有共享机器/轮次，d 无法被 A/B 对比夹逼；
        # 仅有的界来自变量域：b-o in [-20,100]，观测 b-o+d=60 给出
        # d = 60-(b-o) in [60-100, 60-(-20)] = [-40, 80]，
        # 再与声明范围 [-50,50] 相交得 [-40,50]。
        self.assertEqual((result.diff_min, result.diff_max), (-40, 50))
        self.assertEqual(result.width, 91)
        assert_witness_valid(self, model, result.low_witness, observations)
        assert_witness_valid(self, model, result.high_witness, observations)
        feasible_d = feasible_d_via_constraints(model, observations)
        self.assertEqual(feasible_d, list(range(-40, 51)))

    def test_single_version_only_design_reports_full_domain(self):
        """所有机器都只测一个版本时，版本差完全不可区分。"""
        model = BenchmarkModel(
            ["m1", "m2"], ["r1"], 0, 100, 0, 20, -10, 10
        )
        observations = [
            Observation("m1", "r1", 90, treatment=False),
            Observation("m2", "r1", 80, treatment=False),
        ]
        result = model.analyze(observations)
        self.assertFalse(result.identifiable)
        self.assertEqual((result.diff_min, result.diff_max), (-10, 10))
        feasible_d = feasible_d_via_constraints(model, observations)
        self.assertEqual(feasible_d, list(range(-10, 11)))

    def test_follow_up_on_disconnected_component_cannot_shrink_diff(self):
        """补测仍在断连组件内时，最坏剩余区间不会缩小。"""
        model = BenchmarkModel(
            ["m1", "m2"], ["r1", "r2"], 0, 100, 0, 20, -50, 50
        )
        observations = [
            Observation("m1", "r1", 60, treatment=False),
            Observation("m2", "r2", 50, treatment=False),
        ]
        # 两个组件尚未测过实验版本：在组件内测 B 会把 d 夹到单点；
        # 而跨组件的桥接补测只连接机器/轮次，对 d 的夹逼更弱。
        within = Candidate("m1", "r1", treatment=True)
        bridging = Candidate("m1", "r2", treatment=True)
        planning = model.plan_next(observations, [bridging, within])
        self.assertEqual(planning.chosen, within)
        within_eval = next(
            e for e in planning.evaluations if e.candidate == within
        )
        bridge_eval = next(
            e for e in planning.evaluations if e.candidate == bridging
        )
        self.assertLessEqual(
            within_eval.worst_remaining_width,
            bridge_eval.worst_remaining_width,
        )
        # 桥接补测仍能提供一定信息，最坏区间严格小于原始全范围
        self.assertLess(bridge_eval.worst_remaining_width, 101)

    def test_infeasible_single_version_observation_still_detected(self):
        model = BenchmarkModel(["m1"], ["r1"], 0, 10, 0, 0, -5, 5)
        # b in [0,10], o=0，却观测到耗时 50
        observations = [Observation("m1", "r1", 50, treatment=False)]
        with self.assertRaises(InfeasibleObservationsError):
            model.analyze(observations)


if __name__ == "__main__":
    unittest.main()
