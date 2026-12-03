"""Correctness tests for the exact solver: hand-computed boundary cases,
tie-breaks, constraint semantics, and randomized cross-checks against an
independent brute-force oracle and both DP backends."""

import os
import random
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _support import all_backends_agree, assert_feasible, random_problem  # noqa: E402
from line_configurator import (  # noqa: E402
    Band,
    Carrier,
    ConfigError,
    ConfigProblem,
    PowerTable,
    solve,
    solve_bruteforce,
    solve_exact,
    solve_pareto,
    solve_sparse,
)


def linear_table(max_level: int, unit: int = 1) -> PowerTable:
    return PowerTable(powers=[unit * b for b in range(max_level + 1)])


class TestHandComputedCases(unittest.TestCase):
    def test_max_bits_under_total_budget_lex_tiebreak(self):
        # Two linear carriers (power == tier), budget 3, loose adjacency.
        # Max bits = 3 with four allocations of equal power 3; the lex-smallest
        # frequency-ascending vector is (0, 3).
        p = ConfigProblem(
            [Carrier(0.0, linear_table(3)), Carrier(1.0, linear_table(3))],
            total_power=3,
            max_level_diff=100,
        )
        sol = solve_exact(p)
        self.assertEqual(sol.bits, 3)
        self.assertEqual(sol.power, 3)
        self.assertEqual(sol.levels, (0, 3))
        assert_feasible(p, sol)

    def test_power_tiebreak_precedes_lex(self):
        # C0: p=[0,1,3] (tier2 cheap); C1: p=[0,5,6]. Budget 6.
        # Max bits = 2.  (2,0) costs 3 (min power) but is lex-largest;
        # (0,2)/(1,1) cost 6 and are lex-smaller.  Power wins -> (2,0).
        p = ConfigProblem(
            [
                Carrier(0.0, PowerTable(powers=[0, 1, 3])),
                Carrier(1.0, PowerTable(powers=[0, 5, 6])),
            ],
            total_power=6,
            max_level_diff=100,
        )
        sol = solve_exact(p)
        self.assertEqual((sol.bits, sol.power, sol.levels), (2, 3, (2, 0)))
        assert_feasible(p, sol)

    def test_equal_power_tie_uses_lex_vector(self):
        # Unit-linear tables with budget 4: max bits = 4 via sum-of-tiers 4;
        # feasible vectors are (1,3),(2,2),(3,1) (each tier <= 3).  All have
        # power 4, so the lex-smallest frequency-ascending vector is (1,3).
        p = ConfigProblem(
            [Carrier(0.0, linear_table(3)), Carrier(1.0, linear_table(3))],
            total_power=4,
            max_level_diff=100,
        )
        sol = solve_exact(p)
        self.assertEqual(sol.bits, 4)
        self.assertEqual(sol.power, 4)
        self.assertEqual(sol.levels, (1, 3))

    def test_adjacency_difference_binds_across_band_boundary(self):
        # Cheap carrier C0 (linear) next to expensive C1; D=1 and budget 3
        # would like (3,0), but |3-0|=3 > 1.  The edge crosses the band
        # boundary between the two bands, and band boundaries do NOT cut it.
        p = ConfigProblem(
            [
                Carrier(0.0, linear_table(3)),
                Carrier(1.0, PowerTable(powers=[0, 100, 101, 102])),
            ],
            total_power=3,
            max_level_diff=1,
            bands=[Band("left", 1000, indices=(0,)), Band("right", 1000, indices=(1,))],
        )
        sol = solve_exact(p)
        self.assertEqual(sol.levels, (1, 0))
        self.assertEqual(sol.bits, 1)
        assert_feasible(p, sol)

    def test_mask_truncates_adjacency_chain(self):
        # Same geometry as above but C1 is masked: the chain is cut, so C0 may
        # run to tier 3 while the masked carrier stays at 0.
        p = ConfigProblem(
            [
                Carrier(0.0, linear_table(3)),
                Carrier(1.0, PowerTable(powers=[0, 100, 101, 102]), masked=True),
            ],
            total_power=3,
            max_level_diff=1,
            bands=[Band("left", 1000, indices=(0,)), Band("right", 1000, indices=(1,))],
        )
        sol = solve_exact(p)
        self.assertEqual(sol.levels, (3, 0))
        self.assertEqual(sol.bits, 3)
        self.assertEqual(sol.band_powers, (3, 0))
        assert_feasible(p, sol)

    def test_per_band_power_limits_bind(self):
        p = ConfigProblem(
            [
                Carrier(0.0, linear_table(4)),
                Carrier(1.0, linear_table(4)),
                Carrier(2.0, linear_table(4)),
            ],
            total_power=100,
            max_level_diff=100,
            bands=[
                Band("b0", 2, start=0, end=1),   # carrier 0 capped at power 2
                Band("b12", 1, start=1, end=3),  # carriers 1,2 share cap 1
            ],
        )
        sol = solve_exact(p)
        # C0 -> tier 2 (power 2).  The shared b12 cap of 1 lets exactly one of
        # C1/C2 load tier 1.  Both placements give bits 3 and power 3; the
        # lex-smallest frequency-ascending vector puts the smaller tier (0)
        # on the earlier carrier C1 and tier 1 on C2 -> (2, 0, 1).
        self.assertEqual(sol.levels, (2, 0, 1))
        self.assertEqual(sol.bits, 3)
        self.assertEqual(sol.band_powers, (2, 1))
        assert_feasible(p, sol)

    def test_overlapping_band_membership_accounts_twice(self):
        # Carrier 0 belongs to both bands; its power counts against both caps.
        p = ConfigProblem(
            [Carrier(0.0, linear_table(3)), Carrier(1.0, linear_table(3))],
            total_power=100,
            max_level_diff=100,
            bands=[
                Band("both-a", 2, indices=(0,)),
                Band("both-b", 2, indices=(0,)),
                Band("c1", 3, indices=(1,)),
            ],
        )
        sol = solve_exact(p)
        self.assertEqual(sol.levels[0], 2)  # constrained by both caps = 2
        self.assertEqual(sol.levels[1], 3)
        self.assertEqual(sol.band_powers, (2, 2, 3))
        assert_feasible(p, sol)

    def test_zero_diff_forces_uniform_unmasked_chain(self):
        p = ConfigProblem(
            [Carrier(i, linear_table(2)) for i in range(4)],
            total_power=20,
            max_level_diff=0,
        )
        sol = solve_exact(p)
        self.assertEqual(sol.levels, (2, 2, 2, 2))
        assert_feasible(p, sol)

    def test_all_masked_yields_zero(self):
        p = ConfigProblem(
            [Carrier(i, linear_table(3), masked=True) for i in range(3)],
            total_power=10,
            max_level_diff=1,
            bands=[Band("b", 10, start=0, end=3)],
        )
        sol = solve_exact(p)
        self.assertEqual(sol.levels, (0, 0, 0))
        self.assertEqual(sol.bits, 0)
        self.assertEqual(sol.power, 0)
        self.assertEqual(sol.band_powers, (0,))

    def test_tight_budget_all_zero_when_nothing_fits(self):
        # Every first tier costs > budget; tier 0 always feasible.
        p = ConfigProblem(
            [Carrier(0.0, PowerTable(powers=[0, 5])), Carrier(1.0, PowerTable(powers=[0, 7]))],
            total_power=4,
            max_level_diff=10,
        )
        sol = solve_exact(p)
        self.assertEqual(sol.levels, (0, 0))
        self.assertEqual(sol.bits, 0)
        assert_feasible(p, sol)

    def test_determinism_and_method_dispatch(self):
        p = ConfigProblem(
            [Carrier(i, PowerTable(powers=[0, 1 + i, 4 + i])) for i in range(5)],
            total_power=12,
            max_level_diff=2,
            bands=[Band("b", 30, start=0, end=5)],
        )
        a = solve_exact(p)
        b = solve_exact(p)
        self.assertEqual(a.levels, b.levels)
        self.assertEqual(solve_sparse(p).levels, a.levels)
        self.assertEqual(solve_pareto(p).levels, a.levels)
        self.assertEqual(solve(p).levels, a.levels)
        with self.assertRaises(ConfigError):
            solve_exact(p, method="nope")


class TestRandomizedCrossChecks(unittest.TestCase):
    def test_integer_instances_match_bruteforce_and_both_dp(self):
        rng = random.Random(20261204)
        for trial in range(80):
            p = random_problem(rng)
            with self.subTest(trial=trial, n=p.n):
                all_backends_agree(p)

    def test_float_instances_pareto_matches_bruteforce(self):
        rng = random.Random(99)
        for trial in range(40):
            p = random_problem(rng, float_powers=True)
            brute = solve_bruteforce(p, max_assignments=100_000)
            pareto = solve_pareto(p)
            self.assertEqual(pareto.levels, brute.levels, msg=f"trial {trial}: {p}")
            assert_feasible(p, pareto)

    def test_many_seeds_small_matrix(self):
        # Explicit seed sweep over tiny instances to widen coverage of the
        # mask/band/D interleaving space.
        for seed in range(30):
            rng = random.Random(seed)
            p = random_problem(rng, n=rng.randint(1, 6))
            all_backends_agree(p)


class TestScaleSmoke(unittest.TestCase):
    def test_24_carrier_structured_multiband_is_fast_and_feasible(self):
        # Structured measured tables (small integer power range) with three
        # bands: the regime described by the task ("二十余个载波的小表").
        rng = random.Random(7)
        carriers = []
        for i in range(24):
            margins = [rng.randint(1, 3), rng.randint(2, 5), rng.randint(4, 8)]
            powers = [0]
            acc = 0
            for m in margins:
                acc += m
                powers.append(acc)
            carriers.append(Carrier(frequency=1000.0 + i * 10, table=PowerTable(powers=powers)))
        bands = [
            Band("low", 90, start=0, end=8),
            Band("mid", 110, start=8, end=16),
            Band("high", 130, start=16, end=24),
        ]
        p = ConfigProblem(carriers, total_power=260, max_level_diff=2, bands=bands)
        t0 = time.perf_counter()
        sol = solve_exact(p)
        dt = time.perf_counter() - t0
        assert_feasible(p, sol)
        # Frozen optimum for this seeded synthetic table (cross-checked against
        # the independent sparse DP during development: same vector/metrics).
        self.assertEqual((sol.bits, sol.power), (71, 260))
        self.assertLess(dt, 10.0, f"solve took {dt:.2f}s")
        # Determinism and explicit Pareto-backend agreement.
        self.assertEqual(solve_exact(p).levels, sol.levels)
        self.assertEqual(solve_pareto(p).levels, sol.levels)


if __name__ == "__main__":
    unittest.main(verbosity=2)
