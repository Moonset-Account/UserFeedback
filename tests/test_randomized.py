"""随机合成小域实例：差分约束求解器与完全枚举逐项对账。"""

import random
import unittest

from benchmark_compare import (
    BenchmarkModel,
    Candidate,
    InfeasibleObservationsError,
    Observation,
)

from tests._helpers import (
    assert_witness_valid,
    brute_force_expression_extrema,
    brute_force_feasible_d,
    feasible_d_via_constraints,
)


class RandomizedCrossCheckTest(unittest.TestCase):
    def _random_instance(self, rng):
        n_machines = rng.randint(1, 2)
        n_rounds = rng.randint(1, 2)
        b_hi = rng.randint(2, 6)
        o_hi = rng.randint(1, 4)
        model = BenchmarkModel(
            [f"m{i}" for i in range(n_machines)],
            [f"r{i}" for i in range(n_rounds)],
            0,
            b_hi,
            0,
            o_hi,
            -4,
            4,
        )
        n_obs = rng.randint(0, 4)
        observations = []
        for _ in range(n_obs):
            treatment = rng.random() < 0.5
            err_low = rng.randint(0, 2)
            err_high = rng.randint(0, 2)
            observations.append(
                Observation(
                    machine_id=rng.choice(model.machine_ids),
                    round_id=rng.choice(model.round_ids),
                    value=rng.randint(-3, 10),
                    err_low=err_low,
                    err_high=err_high,
                    treatment=treatment,
                )
            )
        return model, observations

    def test_range_and_witnesses_match_brute_force(self):
        rng = random.Random(20261205)
        checked = 0
        infeasible = 0
        for _ in range(120):
            model, observations = self._random_instance(rng)
            feasible_d, brute_witnesses = brute_force_feasible_d(
                model, observations
            )
            if not feasible_d:
                infeasible += 1
                with self.assertRaises(InfeasibleObservationsError):
                    model.analyze(observations)
                continue
            result = model.analyze(observations)
            checked += 1
            self.assertEqual(
                [result.diff_min, result.diff_max],
                [feasible_d[0], feasible_d[-1]],
            )
            self.assertEqual(
                result.identifiable, result.diff_min == result.diff_max
            )
            self.assertEqual(
                result.width, result.diff_max - result.diff_min + 1
            )
            self.assertEqual(result.low_witness.diff, feasible_d[0])
            self.assertEqual(result.high_witness.diff, feasible_d[-1])
            assert_witness_valid(
                self, model, result.low_witness, observations
            )
            assert_witness_valid(
                self, model, result.high_witness, observations
            )
            # 求解器 witness 的耗时必须与枚举 witness 同样落在观测区间内
            for d, witness in (
                (result.diff_min, result.low_witness),
                (result.diff_max, result.high_witness),
            ):
                self.assertIn(d, brute_witnesses)
        # 保证两类分支都被实际跑到
        self.assertGreater(checked, 45)
        self.assertGreater(infeasible, 0)

    def test_feasible_d_set_is_contiguous(self):
        """参数化负环夹出的可行 d 集合必须是连续整数区间（规划依赖此性质）。"""
        rng = random.Random(777)
        for _ in range(40):
            model, observations = self._random_instance(rng)
            feasible_d, _ = brute_force_feasible_d(model, observations)
            if len(feasible_d) >= 2:
                self.assertEqual(
                    feasible_d, list(range(feasible_d[0], feasible_d[-1] + 1))
                )

    def test_expression_extrema_match_brute_force(self):
        """规划所用真实耗时极值必须与全枚举一致（含基线/实验两个版本）。"""
        rng = random.Random(31337)
        checked = 0
        for _ in range(40):
            model, observations = self._random_instance(rng)
            feasible_d, _ = brute_force_feasible_d(model, observations)
            if not feasible_d:
                continue
            model.analyze(observations)
            for treatment in (True, False):
                m = rng.choice(model.machine_ids)
                r = rng.choice(model.round_ids)
                got_min, got_max = model._expression_extrema(m, r, treatment)
                want_min, want_max = brute_force_expression_extrema(
                    model, observations, m, r, treatment
                )
                self.assertEqual(got_min, want_min)
                self.assertEqual(got_max, want_max)
                self.assertLessEqual(got_min, got_max)
                checked += 1
        self.assertGreater(checked, 20)

    def test_planning_legal_values_are_exactly_feasible(self):
        rng = random.Random(909)
        for _ in range(25):
            model, observations = self._random_instance(rng)
            feasible_d, _ = brute_force_feasible_d(model, observations)
            if not feasible_d:
                continue
            candidates = [
                Candidate(
                    machine_id=m,
                    round_id=r,
                    treatment=treatment,
                    err_low=rng.randint(0, 1),
                    err_high=rng.randint(0, 1),
                )
                for m in model.machine_ids
                for r in model.round_ids
                for treatment in (True, False)
            ]
            planning = model.plan_next(observations, candidates)
            self.assertIsNotNone(planning.chosen)
            for evaluation in planning.evaluations:
                # 枚举每个合法结果，独立验证补测后区间与全枚举一致
                for value, new_min, new_max in evaluation.results:
                    augmented = list(observations) + [
                        Observation(
                            machine_id=evaluation.candidate.machine_id,
                            round_id=evaluation.candidate.round_id,
                            value=value,
                            err_low=evaluation.candidate.err_low,
                            err_high=evaluation.candidate.err_high,
                            treatment=evaluation.candidate.treatment,
                        )
                    ]
                    brute_d, _ = brute_force_feasible_d(model, augmented)
                    self.assertTrue(brute_d)
                    self.assertEqual([new_min, new_max], [brute_d[0], brute_d[-1]])
                # 最坏/最好宽度与逐结果宽度一致
                widths = [hi - lo + 1 for _, lo, hi in evaluation.results]
                self.assertEqual(
                    evaluation.worst_remaining_width, max(widths)
                )
                self.assertEqual(
                    evaluation.best_remaining_width, min(widths)
                )
            # 选中者确实具有最小最坏宽度
            worsts = [e.worst_remaining_width for e in planning.evaluations]
            self.assertEqual(
                planning.worst_remaining_width, min(worsts)
            )
            self.assertEqual(
                planning.evaluations[
                    worsts.index(min(worsts))
                ].candidate,
                planning.chosen,
            )


if __name__ == "__main__":
    unittest.main()
