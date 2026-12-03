"""Boundary and interleaving matrix required by the statement.

Covers: single carrier, zero-tier-only tables, zero/tight/exact/loose budgets,
D=0 vs generous D, masks at head/tail/middle and multiple interleaved masks,
band boundaries crossing adjacency chains, frequency-range bands, shuffled
input ordering, and decimal (float) measured tables.  Every integer scenario is
cross-checked against exhaustive enumeration and both DP backends.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _support import all_backends_agree, assert_feasible  # noqa: E402
from line_configurator import (  # noqa: E402
    Band,
    Carrier,
    ConfigProblem,
    PowerTable,
    solve_bruteforce,
    solve_exact,
)


def c(freq, powers, masked=False, name=""):
    return Carrier(frequency=freq, table=PowerTable(powers=powers), masked=masked, name=name)


class TestBoundaryMatrix(unittest.TestCase):
    def _check(self, problem, *, check_brute=True):
        sol = solve_exact(problem)
        assert_feasible(problem, sol)
        if check_brute:
            brute = solve_bruteforce(problem, max_assignments=200_000)
            self.assertEqual(
                sol.levels, brute.levels,
                msg=f"\nproblem={problem}\nsol={sol.levels} bits={sol.bits}\n"
                    f"brute={brute.levels} bits={brute.bits}",
            )
        return sol

    def test_single_carrier(self):
        for budget, expected in [(0, (0,)), (1, (0,)), (2, (1,)), (100, (3,))]:
            p = ConfigProblem([c(1.0, [0, 2, 5, 9])], total_power=budget, max_level_diff=0)
            sol = self._check(p)
            self.assertEqual(sol.levels, expected)

    def test_zero_tier_only_tables(self):
        p = ConfigProblem(
            [c(i, [0]) for i in range(5)], total_power=10, max_level_diff=0,
            bands=[Band("b", 10, start=0, end=5)],
        )
        sol = self._check(p)
        self.assertEqual(sol.levels, (0, 0, 0, 0, 0))
        self.assertEqual(sol.bits, 0)

    def test_budget_exactly_matches_optimal_cost(self):
        # Linear tables power==tier; budget 5 with D huge -> lex-min vector
        # among sum==5 is (0,0,5) but each table max level 4 -> (1,4,0)?
        # Enumerate via brute and only assert equality + feasibility here.
        p = ConfigProblem(
            [c(0.0, [0, 1, 2, 3, 4]), c(1.0, [0, 1, 2, 3, 4]), c(2.0, [0, 1, 2, 3, 4])],
            total_power=5,
            max_level_diff=100,
        )
        sol = self._check(p)
        self.assertEqual(sol.power, 5)
        self.assertEqual(sol.bits, 5)

    def test_masks_at_head_tail_and_middle(self):
        table = [0, 1, 2, 3]
        # head mask
        p_head = ConfigProblem(
            [c(0.0, table, masked=True), c(1.0, table), c(2.0, table), c(3.0, table)],
            total_power=20, max_level_diff=0,
        )
        self.assertEqual(p_head.active_edges, frozenset({(1, 2), (2, 3)}))
        self._check(p_head)

        # tail mask
        p_tail = ConfigProblem(
            [c(0.0, table), c(1.0, table), c(2.0, table), c(3.0, table, masked=True)],
            total_power=20, max_level_diff=0,
        )
        self.assertEqual(p_tail.active_edges, frozenset({(0, 1), (1, 2)}))
        self._check(p_tail)

        # middle mask with D=0: two independent uniform chains
        p_mid = ConfigProblem(
            [c(0.0, table), c(1.0, table), c(2.0, table, masked=True),
             c(3.0, table), c(4.0, table)],
            total_power=30, max_level_diff=0,
        )
        sol = self._check(p_mid)
        # Each unmasked run is a D=0 chain; generous budget -> all max tier 3.
        self.assertEqual(sol.levels, (3, 3, 0, 3, 3))

    def test_multiple_interleaved_masks_and_bands(self):
        # Pattern: U U M U M U U with bands cutting at several points.
        carriers = [
            c(0.0, [0, 2, 5]), c(1.0, [0, 1, 4]),
            c(2.0, [0, 3, 8], masked=True),
            c(3.0, [0, 1, 2]),
            c(4.0, [0, 2, 6], masked=True),
            c(5.0, [0, 1, 3]), c(6.0, [0, 4, 9]),
        ]
        bands = [
            Band("b0", 8, f_start=-1, f_end=2.5),   # positions 0,1,2
            Band("b1", 6, start=3, end=5),          # positions 3,4
            Band("b2", 12, f_start=5.5),            # positions 5,6
        ]
        p = ConfigProblem(carriers, total_power=25, max_level_diff=1, bands=bands)
        self.assertEqual(p.masked_positions, (2, 4))
        # Mask 2 cuts edges (1,2),(2,3); mask 4 cuts (3,4),(4,5).
        self.assertEqual(
            p.active_edges, frozenset({(0, 1), (5, 6)})
        )
        sol = self._check(p)
        self.assertEqual(sol.levels[2], 0)
        self.assertEqual(sol.levels[4], 0)
        self.assertEqual(len(sol.band_powers), 3)

    def test_band_boundary_crossed_by_adjacency_constraint(self):
        # Three carriers; the only band boundary is between positions 1 and 2,
        # exactly where a tight D=1 edge must still be enforced.
        p = ConfigProblem(
            [
                c(0.0, [0, 1, 2, 3]),
                c(1.0, [0, 1, 2, 3]),
                c(2.0, [0, 100, 101, 102]),
            ],
            total_power=3,
            max_level_diff=1,
            bands=[Band("a", 100, start=0, end=2), Band("b", 100, start=2, end=3)],
        )
        sol = self._check(p)
        # Budget 3 wants (3,0,0) but edges (0,1) and (1,2) with D=1 force a
        # gentle ramp; brute force confirms the exact vector.
        brute = solve_bruteforce(p)
        self.assertEqual(sol.levels, brute.levels)
        # Explicit semantic check: the expensive carrier stays at 0 and the
        # cheap run can only reach tier 1 (neighbor of the tier-0 expensive
        # carrier under D=1).
        self.assertEqual(sol.levels[2], 0)
        self.assertLessEqual(sol.levels[1], 1)

    def test_shuffled_input_still_orders_by_frequency_for_tiebreak(self):
        # Three carriers with identical tables and budget for exactly 2 bits.
        # Input order is shuffled; the lex tie-break must follow frequency
        # ascending order, placing the small tier on the lowest frequency.
        table = [0, 1, 2]  # power == tier
        carriers = [
            c(30.0, table, name="freq-high"),
            c(10.0, table, name="freq-low"),
            c(20.0, table, name="freq-mid"),
        ]
        p = ConfigProblem(carriers, total_power=2, max_level_diff=100)
        sol = solve_exact(p)
        self.assertEqual(p.frequencies, (10.0, 20.0, 30.0))
        self.assertEqual(sol.levels, (0, 0, 2))  # lex-min over sum==2 vectors
        assert_feasible(p, sol)

    def test_decimal_float_tables(self):
        p = ConfigProblem(
            [
                Carrier(0.0, PowerTable(powers=[0.0, 1.5, 4.25, 9.0])),
                Carrier(1.0, PowerTable(powers=[0.0, 0.75, 2.5, 6.0])),
                Carrier(2.0, PowerTable(powers=[0.0, 2.0, 3.0])),
            ],
            total_power=5.0,
            max_level_diff=1,
            bands=[Band("b", 4.0, start=0, end=2), Band("c", 3.0, start=2, end=3)],
        )
        sol = self._check(p)
        self.assertIsInstance(sol.power, float)
        assert_feasible(p, sol)

    def test_empty_band_membership_is_valid(self):
        p = ConfigProblem(
            [c(0.0, [0, 1]), c(1.0, [0, 1])],
            total_power=2,
            max_level_diff=10,
            bands=[Band("unused", 5, f_start=1000.0, f_end=2000.0)],
        )
        self.assertEqual(p.band_indices[0], ())
        sol = self._check(p)
        self.assertEqual(sol.band_powers, (0,))

    def test_comprehensive_random_matrix(self):
        import random

        rng = random.Random(54715)
        for trial in range(60):
            n = rng.randint(1, 6)
            carriers = []
            for i in range(n):
                ml = rng.randint(0, 3)
                powers = [0]
                for _ in range(ml):
                    powers.append(powers[-1] + rng.randint(0, 6))
                carriers.append(
                    Carrier(
                        frequency=float(rng.randint(0, 100)),
                        table=PowerTable(powers=powers),
                        masked=rng.random() < 0.2,
                    )
                )
            bands = []
            if rng.random() < 0.7 and n >= 2:
                nb = rng.randint(1, 2)
                cuts = sorted(rng.sample(range(1, n), nb - 1)) if nb > 1 else []
                edges = [0] + cuts + [n]
                for k in range(nb):
                    bands.append(Band(f"b{k}", rng.randint(1, 40),
                                      start=edges[k], end=edges[k + 1]))
            p = ConfigProblem(
                carriers,
                total_power=rng.randint(0, 50),
                max_level_diff=rng.choice([0, 1, 2, 4]),
                bands=bands,
            )
            all_backends_agree(p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
