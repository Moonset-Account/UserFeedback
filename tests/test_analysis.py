"""手算场景：共享基线/轮次偏移下的版本差推断。"""

import unittest

from benchmark_compare import (
    BenchmarkModel,
    InfeasibleObservationsError,
    Observation,
)

from tests._helpers import (
    assert_witness_valid,
    feasible_d_via_constraints,
)


class HandBuiltAnalysisTest(unittest.TestCase):
    def build_model(self):
        # b_m in [0,100], o_r in [0,20], d in [-50,50]
        return BenchmarkModel(
            ["m1", "m2"], ["r1", "r2"], 0, 100, 0, 20, -50, 50
        )

    def test_identified_difference_with_pins(self):
        """同机同轮补钉 b、o 后，版本差被夹成单点 d=4。"""
        model = self.build_model()
        observations = [
            # 钉住 m1 基线：r1 上 A、B 同轮，差就是 d
            Observation("m1", "r1", 90, treatment=False),
            Observation("m1", "r1", 94, treatment=True),
            # 钉住 m2 基线（r2 轮）
            Observation("m2", "r2", 80, treatment=False),
            Observation("m2", "r2", 84, treatment=True),
        ]
        result = model.analyze(observations)
        self.assertEqual((result.diff_min, result.diff_max), (4, 4))
        self.assertTrue(result.identifiable)
        self.assertEqual(result.width, 1)
        assert_witness_valid(self, model, result.low_witness, observations)
        assert_witness_valid(self, model, result.high_witness, observations)
        # 钉死的同轮 A/B 差在配置中必须恰好为 4
        for witness in (result.low_witness, result.high_witness):
            self.assertEqual(
                witness.timing("m1", "r1", True)
                - witness.timing("m1", "r1", False),
                4,
            )

    def test_interval_observation_gives_range(self):
        """带误差区间的观测给出范围 d in [3,5]，两端都有可达配置。"""
        model = self.build_model()
        observations = [
            Observation("m1", "r1", 90, treatment=False),
            Observation("m1", "r1", 94, err_low=1, err_high=1, treatment=True),
            Observation("m2", "r2", 80, treatment=False),
            Observation("m2", "r2", 84, err_low=1, err_high=1, treatment=True),
        ]
        result = model.analyze(observations)
        self.assertEqual((result.diff_min, result.diff_max), (3, 5))
        self.assertFalse(result.identifiable)
        self.assertEqual(result.width, 3)
        for witness, d in (
            (result.low_witness, 3),
            (result.high_witness, 5),
        ):
            self.assertEqual(witness.diff, d)
            assert_witness_valid(self, model, witness, observations)

    def test_staggered_machines_and_rounds(self):
        """两台机各测不同 (机,轮,版本) 组合，交错连接仍能夹出 d in [8,10]。"""
        model = self.build_model()
        observations = [
            Observation("m1", "r1", 90, treatment=False),   # b1-o1=90
            Observation("m1", "r2", 100, err_low=2, err_high=2, treatment=True),
            Observation("m2", "r2", 85, treatment=False),   # b2-o2=85
            Observation("m2", "r1", 93, treatment=True),    # b2-o1+d=93
        ]
        result = model.analyze(observations)
        self.assertEqual((result.diff_min, result.diff_max), (8, 10))
        assert_witness_valid(self, model, result.low_witness, observations)
        assert_witness_valid(self, model, result.high_witness, observations)
        # 与逐 d 差分约束可行性判断逐值比对
        feasible_d = feasible_d_via_constraints(model, observations)
        self.assertEqual(feasible_d, [8, 9, 10])
        self.assertEqual(result.low_witness.diff, feasible_d[0])
        self.assertEqual(result.high_witness.diff, feasible_d[-1])

    def test_asymmetric_error_band(self):
        """非对称误差区间：真实值允许 [y-err_low, y+err_high]。"""
        model = self.build_model()
        observations = [
            Observation("m1", "r1", 90, treatment=False),
            Observation("m1", "r1", 94, err_low=2, err_high=5, treatment=True),
            Observation("m2", "r2", 80, treatment=False),
            Observation("m2", "r2", 84, err_low=2, err_high=5, treatment=True),
        ]
        result = model.analyze(observations)
        # d 属于 [94-2-90, 94+5-90] = [2, 9]
        self.assertEqual((result.diff_min, result.diff_max), (2, 9))
        assert_witness_valid(self, model, result.low_witness, observations)
        assert_witness_valid(self, model, result.high_witness, observations)
        feasible_d = feasible_d_via_constraints(model, observations)
        self.assertEqual(feasible_d, list(range(2, 10)))

    def test_infeasible_observations_raise(self):
        """互相矛盾的精确观测不存在任何整数配置，应显式报错。"""
        model = self.build_model()
        observations = [
            Observation("m1", "r1", 90, treatment=False),
            Observation("m1", "r1", 94, treatment=True),
            Observation("m2", "r2", 80, treatment=False),
            Observation("m2", "r2", 90, treatment=True),  # 要求 d=10
        ]
        with self.assertRaises(InfeasibleObservationsError):
            model.analyze(observations)

    def test_range_clipped_by_declared_diff_domain(self):
        """观测本身允许更宽 d，但结果必须被声明的版本差范围截断。"""
        model = BenchmarkModel(
            ["m1"], ["r1"], 0, 100, 0, 20, 0, 6
        )
        observations = [
            Observation("m1", "r1", 90, treatment=False),
            Observation("m1", "r1", 94, err_low=5, err_high=5, treatment=True),
        ]
        result = model.analyze(observations)
        # 观测允许 d in [-1, 9]，声明范围 [0, 6]
        self.assertEqual((result.diff_min, result.diff_max), (0, 6))
        assert_witness_valid(self, model, result.low_witness, observations)
        assert_witness_valid(self, model, result.high_witness, observations)


if __name__ == "__main__":
    unittest.main()
