"""补测规划：极小化任何合法结果后的最坏剩余区间。"""

import unittest

from benchmark_compare import (
    BenchmarkModel,
    Candidate,
    Observation,
)

from tests._helpers import assert_witness_valid


class PlanningTest(unittest.TestCase):
    def _model(self):
        return BenchmarkModel(
            ["m1", "m2"], ["r1", "r2"], 0, 100, 0, 20, -50, 50
        )

    def _observations(self):
        return [
            Observation("m1", "r1", 90, treatment=False),
            Observation("m1", "r1", 94, err_low=1, err_high=1, treatment=True),
            Observation("m2", "r2", 80, treatment=False),
            Observation("m2", "r2", 84, err_low=1, err_high=1, treatment=True),
        ]

    def test_every_legal_result_leaves_nonempty_interval(self):
        model = self._model()
        observations = self._observations()
        result = model.analyze(observations)
        self.assertEqual((result.diff_min, result.diff_max), (3, 5))

        planning = model.plan_next(
            observations,
            [Candidate("m1", "r2", treatment=True)],
        )
        evaluation = planning.evaluations[0]
        # 每个合法结果补测后仍应可行，且新区间是当前区间的子集
        for value, new_min, new_max in evaluation.results:
            self.assertLessEqual(new_min, new_max)
            self.assertGreaterEqual(new_min, result.diff_min)
            self.assertLessEqual(new_max, result.diff_max)
            self.assertIn(value, evaluation.legal_values)
        self.assertEqual(
            len(evaluation.results), len(evaluation.legal_values)
        )

    def test_worst_width_is_maximum_over_legal_results(self):
        model = self._model()
        observations = self._observations()
        planning = model.plan_next(
            observations,
            [Candidate("m1", "r2", treatment=True)],
        )
        evaluation = planning.evaluations[0]
        widths = [hi - lo + 1 for _, lo, hi in evaluation.results]
        self.assertEqual(evaluation.worst_remaining_width, max(widths))
        self.assertEqual(evaluation.best_remaining_width, min(widths))

    def test_chooses_candidate_with_smallest_worst_case(self):
        model = self._model()
        observations = self._observations()
        strong = Candidate("m1", "r1", treatment=True)  # 同轮直接夹 d
        weak = Candidate("m1", "r2", treatment=True)    # 跨轮，信息更弱
        planning = model.plan_next(observations, [weak, strong])
        self.assertEqual(planning.chosen, strong)
        strong_eval = next(e for e in planning.evaluations if e.candidate == strong)
        weak_eval = next(e for e in planning.evaluations if e.candidate == weak)
        self.assertLessEqual(
            strong_eval.worst_remaining_width, weak_eval.worst_remaining_width
        )

    def test_tie_break_keeps_declared_order(self):
        """最坏区间相同时，选择候选列表中的第一个。"""
        model = self._model()
        observations = self._observations()
        first = Candidate("m1", "r1", treatment=True)
        second = Candidate("m2", "r2", treatment=True)
        planning = model.plan_next(observations, [first, second])
        self.assertEqual(
            planning.evaluations[0].worst_remaining_width,
            planning.evaluations[1].worst_remaining_width,
        )
        self.assertEqual(planning.chosen, first)

    def test_measurement_error_widens_legal_values_and_worst_case(self):
        model = self._model()
        observations = self._observations()
        exact = Candidate("m1", "r1", treatment=True)
        noisy = Candidate(
            "m1", "r1", treatment=True, err_low=2, err_high=2
        )
        planning = model.plan_next(observations, [exact, noisy])
        exact_eval = next(e for e in planning.evaluations if e.candidate == exact)
        noisy_eval = next(e for e in planning.evaluations if e.candidate == noisy)
        self.assertGreater(
            len(noisy_eval.legal_values), len(exact_eval.legal_values)
        )
        self.assertGreaterEqual(
            noisy_eval.worst_remaining_width,
            exact_eval.worst_remaining_width,
        )

    def test_plan_with_no_candidates(self):
        model = self._model()
        observations = self._observations()
        planning = model.plan_next(observations, [])
        self.assertIsNone(planning.chosen)
        self.assertEqual(planning.evaluations, ())
        self.assertIsNone(planning.worst_remaining_width)
        self.assertEqual(planning.current_width, 3)

    def test_planning_uses_fresh_state_for_analysis(self):
        """规划过程中的临时补测不能污染后续 analyze 的结果。"""
        model = self._model()
        observations = self._observations()
        model.plan_next(observations, [Candidate("m1", "r2", treatment=True)])
        after = model.analyze(observations)
        self.assertEqual((after.diff_min, after.diff_max), (3, 5))
        assert_witness_valid(self, model, after.low_witness, observations)

    def test_baseline_version_candidate_is_allowed(self):
        model = self._model()
        observations = self._observations()
        planning = model.plan_next(
            observations, [Candidate("m1", "r2", treatment=False)]
        )
        self.assertIsNotNone(planning.chosen)
        for value, lo, hi in planning.evaluations[0].results:
            self.assertLessEqual(lo, hi)


if __name__ == "__main__":
    unittest.main()
