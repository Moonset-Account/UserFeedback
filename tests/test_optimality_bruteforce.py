"""Cross-check the DP/Dijkstra planner against an independent exhaustive
enumeration of every merge tree and every topological execution order."""

import random
import unittest

from external_plan import InfeasiblePlanError, plan_merges, recompute_plan
from external_plan.codec import DEFAULT_CODEC

from _support import CountingCodec, brute_force_optimum, make_runs


def assert_matches_brute(testcase, runs, fan_in, peak, codec=DEFAULT_CODEC):
    plan = plan_merges(
        runs, fan_in=fan_in, temp_peak_bytes=peak, codec=codec
    )
    best_cost, best_peak, _order, n_plans = brute_force_optimum(
        list(runs), fan_in, peak, codec
    )
    testcase.assertIsNotNone(
        best_cost,
        msg=f"brute force found no feasible plan but planner returned one "
        f"(F={fan_in}, P={peak})",
    )
    testcase.assertGreater(n_plans, 0)
    testcase.assertEqual(
        plan.total_bytes,
        best_cost,
        msg=(
            f"planner cost {plan.total_bytes} != exhaustive optimum {best_cost} "
            f"(F={fan_in}, P={peak}, codec={type(codec).__name__})"
        ),
    )
    testcase.assertLessEqual(plan.peak_temp_bytes, peak if peak is not None else 10**18)
    report = recompute_plan(plan, codec=codec)
    testcase.assertTrue(report.ok, msg=report.errors)
    return plan


def assert_infeasible_matches_brute(testcase, runs, fan_in, peak,
                                    codec=DEFAULT_CODEC):
    best_cost, _best_peak, _order, n_plans = brute_force_optimum(
        list(runs), fan_in, peak, codec
    )
    testcase.assertIsNone(best_cost)
    testcase.assertEqual(n_plans, 0)
    with testcase.assertRaises(InfeasiblePlanError):
        plan_merges(runs, fan_in=fan_in, temp_peak_bytes=peak, codec=codec)
    testcase.assertIsNone(
        plan_merges(
            runs, fan_in=fan_in, temp_peak_bytes=peak, codec=codec,
            on_infeasible="none",
        )
    )


class TestBruteForceHandCases(unittest.TestCase):
    def test_three_disjoint_all_configs(self):
        runs = make_runs([{1: 1}, {2: 1}, {3: 1}])
        # F=2 requires an intermediate merge whose output coexists with all
        # inputs (peak 15); F=3 can one-shot at the initial peak 9.
        for fan_in, peaks in ((2, (None, 15)), (3, (None, 9, 15))):
            for peak in peaks:
                with self.subTest(fan_in=fan_in, peak=peak):
                    assert_matches_brute(self, runs, fan_in, peak)

    def test_three_disjoint_tight_14_infeasible_for_fan_in_2(self):
        runs = make_runs([{1: 1}, {2: 1}, {3: 1}])
        assert_infeasible_matches_brute(self, runs, 2, 14)
        # Fan-in 3 can one-shot at the initial peak.
        assert_matches_brute(self, runs, 3, 9)

    def test_interleaving_codec_case(self):
        codec = CountingCodec(10)
        runs = make_runs([
            {"a1": 1, "a2": 1},
            {"a1": 1, "a2": 1},
            {"c1": 1, "c2": 1, "c3": 1},
            {"c1": 1, "c2": 1, "c3": 1},
        ])
        assert_matches_brute(self, runs, 2, 120, codec)
        assert_matches_brute(self, runs, 2, None, codec)
        assert_infeasible_matches_brute(self, runs, 2, 119, codec)


class TestBruteForceTrapCase(unittest.TestCase):
    TRAP = [
        {0: 1, 1: 1, 2: 3, 3: 1, 4: 1, 5: 2},
        {0: 2, 1: 3, 2: 3, 3: 3, 4: 2, 5: 1, 6: 3},
        {9: 2, 10: 1, 16: 1, 18: 3, 21: 2, 27: 2},
        {1: 2, 2: 1, 6: 2, 9: 1},
    ]

    def test_trap_matches_exhaustive_optimum(self):
        runs = make_runs(self.TRAP)
        for peak in (None, 200, 90):
            with self.subTest(peak=peak):
                plan = assert_matches_brute(self, runs, 2, peak)
                self.assertEqual(plan.total_bytes, 198)


class TestBruteForceRandomSmall(unittest.TestCase):
    def _random_runs(self, seed, n):
        rng = random.Random(seed)
        pool = list(range(rng.randint(6, 24)))
        runs = []
        for _ in range(n):
            if rng.random() < 0.7:
                cap = rng.randint(2, len(pool))
                keys = rng.sample(pool[:cap], rng.randint(1, min(7, cap)))
            else:
                keys = rng.sample(pool, rng.randint(1, min(10, len(pool))))
            runs.append({k: rng.randint(1, 6) for k in keys})
        return make_runs(runs)

    def test_random_n4_and_n5(self):
        for seed in range(8):
            n = 4 if seed < 5 else 5
            runs = self._random_runs(100 + seed, n)
            for fan_in in (2, 3, n):
                with self.subTest(seed=seed, n=n, fan_in=fan_in):
                    assert_matches_brute(self, runs, fan_in, None)
            # A tight-ish peak derived from the initial total and a margin.
            from external_plan.model import run_size
            t0 = sum(run_size(r) for r in runs)
            tight = t0 + 12
            with self.subTest(seed=seed, n=n, peak=tight):
                brute_cost, *_ = brute_force_optimum(list(runs), 2, tight)
                if brute_cost is None:
                    assert_infeasible_matches_brute(self, runs, 2, tight)
                else:
                    assert_matches_brute(self, runs, 2, tight)


if __name__ == "__main__":
    unittest.main()
