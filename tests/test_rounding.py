"""Correctness tests for cents_rounding: exact semantics, global optimality
(against exhaustive brute force), PK-order tie-break, negatives and records."""

import os
import random
import sys
import time
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cents_rounding import round_cost_matrix, round_records, to_fraction  # noqa: E402
from support import brute_force_best  # noqa: E402


def assert_matches_oracle(testcase, result, matrix, **kwargs):
    """Compare an operator result against the exhaustive oracle."""
    oracle = brute_force_best(matrix, **kwargs)
    if oracle is None:
        testcase.assertFalse(
            result.ok,
            f"oracle found no feasible assignment but operator returned ok: {result}",
        )
        return None
    best_matrix, best_err, best_lex = oracle
    testcase.assertTrue(result.ok, result.reason)
    testcase.assertEqual(result.matrix, best_matrix)
    testcase.assertEqual(result.total_abs_error, best_err)
    # Conservation identities.
    flat = [v for row in result.matrix for v in row]
    testcase.assertEqual(sum(flat), sum(result.row_totals.values()))
    testcase.assertEqual(sum(flat), sum(result.col_totals.values()))
    for i, r in enumerate(result.row_keys):
        testcase.assertEqual(result.row_totals[r], sum(result.matrix[i]))
    for j, c in enumerate(result.col_keys):
        testcase.assertEqual(
            result.col_totals[c], sum(result.matrix[i][j] for i in range(len(result.row_keys)))
        )
    # Every cell is an adjacent integer of its exact value.
    for i, r in enumerate(result.row_keys):
        for j, c in enumerate(result.col_keys):
            exact = to_fraction(matrix[r][c] if isinstance(matrix, dict)
                                else matrix[i][j])
            v = result.matrix[i][j]
            lo = exact.numerator // exact.denominator
            hi = lo if exact.denominator == 1 else lo + 1
            testcase.assertIn(v, (lo, hi))
    return oracle


class TestBasicRounding(unittest.TestCase):
    def test_single_cell_prefers_nearer_and_half_lex_floor(self):
        r = round_cost_matrix({"D1": {"P1": "0.6"}})
        self.assertTrue(r.ok)
        self.assertEqual(r.matrix, ((1,),))
        self.assertEqual(r.total_abs_error, Fraction(2, 5))

        r = round_cost_matrix({"D1": {"P1": "0.4"}})
        self.assertTrue(r.ok)
        self.assertEqual(r.matrix, ((0,),))
        self.assertEqual(r.total_abs_error, Fraction(2, 5))

        # Exactly halfway: both choices optimal; PK lex picks the smaller.
        r = round_cost_matrix({"D1": {"P1": "0.5"}})
        self.assertTrue(r.ok)
        self.assertEqual(r.matrix, ((0,),))
        self.assertEqual(r.total_abs_error, Fraction(1, 2))
        again = round_cost_matrix({"D1": {"P1": "0.5"}})
        self.assertEqual(again.matrix, r.matrix)

    def test_integer_matrix_unchanged_including_negatives(self):
        matrix = {
            "D1": {"P1": -5, "P2": 3},
            "D2": {"P1": 2, "P2": -7},
        }
        r = round_cost_matrix(matrix)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.matrix, ((-5, 3), (2, -7)))
        self.assertEqual(r.total_abs_error, 0)
        self.assertEqual(r.tie_break_order, ())
        self.assertEqual(r.row_totals, {"D1": -2, "D2": -5})
        self.assertEqual(r.col_totals, {"P1": -3, "P2": -4})

    def test_decimal_strings_are_exact(self):
        matrix = {
            "D1": {"P1": "0.1", "P2": "0.1"},
            "D2": {"P1": "0.1", "P2": "0.1"},
        }
        r = round_cost_matrix(matrix)
        self.assertTrue(r.ok, r.reason)
        # Each 0.1 is closer to 0; row exact sum 0.2 allows B in {0,1},
        # so all-floor (all zero) is optimal and satisfies every margin.
        self.assertEqual(r.matrix, ((0, 0), (0, 0)))
        self.assertEqual(r.total_abs_error, Fraction(2, 5))

        big = "0.12345678901234567890123456789"
        r2 = round_cost_matrix({"D1": {"P1": big}})
        self.assertTrue(r2.ok)
        exact = Fraction(big)
        chosen = Fraction(r2.matrix[0][0])
        self.assertEqual(r2.total_abs_error, abs(chosen - exact))
        self.assertEqual(r2.matrix[0][0], 0)

    def test_negative_values_floor_ceil_semantics(self):
        # -1.2 -> adjacent {-2, -1}; -0.3 -> adjacent {-1, 0}.
        matrix = {"D1": {"P1": "-1.2", "P2": "-0.3"}}
        r = round_cost_matrix(matrix)
        self.assertTrue(r.ok, r.reason)
        i = 0
        for j, exact_s in enumerate(("-1.2", "-0.3")):
            exact = Fraction(exact_s)
            lo = exact.numerator // exact.denominator
            hi = lo if exact.denominator == 1 else lo + 1
            self.assertIn(r.matrix[i][j], (lo, hi))
        # Exact row total -1.5 -> adjacent {-2, -1}; rounded total must match.
        self.assertIn(r.row_totals["D1"], (-2, -1))
        # Brute-force confirms global optimum + tie-break.
        assert_matches_oracle(self, r, matrix)


class TestInputValidationAndBoundaries(unittest.TestCase):
    def test_mixed_integer_and_fraction_cells(self):
        # +0.5 and -0.5 in column P2 sum to exactly 0, so the column total is
        # pinned to 0 (singleton adjacent integer): exactly one of the two
        # half cells rounds up.  PK lex prefers the first cell's floor
        # (D1,P2 -> 0), which pushes the negative half cell to its ceil (0).
        matrix = {"D1": {"P1": 5, "P2": "0.5"}, "D2": {"P1": "-2", "P2": "-0.5"}}
        r = round_cost_matrix(matrix)
        self.assertTrue(r.ok, r.reason)
        # Integer cells stay exactly fixed.
        self.assertEqual(r.matrix[0][0], 5)
        self.assertEqual(r.matrix[1][0], -2)
        # Lex-min optimal assignment under the exact-zero column total.
        self.assertEqual(r.matrix[0][1], 0)
        self.assertEqual(r.matrix[1][1], 0)
        self.assertEqual(r.col_totals["P2"], 0)
        assert_matches_oracle(self, r, matrix)

    def test_unknown_keys_and_bad_shapes_raise(self):
        with self.assertRaises(ValueError):
            round_cost_matrix({"D1": {"P1": "1"}}, fixed_row_totals={"NOPE": 1})
        with self.assertRaises(ValueError):
            round_cost_matrix({"D1": {"P1": "1"}}, fixed_col_totals={"NOPE": 1})
        with self.assertRaises(ValueError):
            round_cost_matrix({"D1": {"P1": "1"}}, locked={("D1", "NOPE"): 0})
        with self.assertRaises(ValueError):
            round_cost_matrix([["1", "2"]])  # list matrix needs keys
        with self.assertRaises(ValueError):
            round_cost_matrix([["1"]], row_keys=["D1", "D2"], col_keys=["P1"])
        with self.assertRaises(ValueError):
            round_cost_matrix({"D1": {"P1": "1"}}, row_order=["D9"])

    def test_non_integral_fixed_total_raises(self):
        with self.assertRaises(ValueError):
            round_cost_matrix({"D1": {"P1": "0.6"}},
                              fixed_row_totals={"D1": Fraction(1, 2)})

    def test_result_is_jsonable_and_records_rename_fields(self):
        r = round_cost_matrix({"D1": {"P1": "0.6"}})
        payload = r.to_jsonable()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["matrix"], [[1]])
        records = r.to_records(row_field="dept", col_field="pool",
                               amount_field="cents")
        self.assertEqual(records, [{"dept": "D1", "pool": "P1", "cents": 1}])


class TestPkTieBreak(unittest.TestCase):
    def test_half_grid_forces_permutation_and_lex_anti_diagonal(self):
        matrix = {
            "D01": {"P01": "0.5", "P02": "0.5"},
            "D02": {"P01": "0.5", "P02": "0.5"},
        }
        r = round_cost_matrix(matrix)
        self.assertTrue(r.ok, r.reason)
        # Every exact row/col sum is 1 (integer), so each degree is exactly 1:
        # only the two permutation matrices are feasible; lex PK scan prefers
        # b(D01,P01)=0 -> anti-diagonal.
        self.assertEqual(r.matrix, ((0, 1), (1, 0)))
        self.assertEqual(
            r.tie_break_order,
            (("D01", "P01"), ("D01", "P02"), ("D02", "P01"), ("D02", "P02")),
        )
        r2 = round_cost_matrix(matrix)
        self.assertEqual(r2.matrix, r.matrix)
        assert_matches_oracle(self, r, matrix)

    def test_primary_key_order_is_value_order_not_insertion_order(self):
        # Integer keys supplied in shuffled insertion order.
        matrix = {
            2: {2: "0.5", 1: "0.5"},
            1: {2: "0.5", 1: "0.5"},
        }
        r = round_cost_matrix(matrix)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.row_keys, (1, 2))
        self.assertEqual(r.col_keys, (1, 2))
        self.assertEqual(r.matrix, ((0, 1), (1, 0)))
        assert_matches_oracle(self, r, matrix)

    def test_explicit_row_order_overrides_sorting(self):
        matrix = {
            "D1": {"P1": "0.5", "P2": "0.5"},
            "D2": {"P1": "0.5", "P2": "0.5"},
        }
        # Reverse PK order: lex scan starts at D2, so the chosen permutation
        # is the identity in the returned (D2,D1) x (P1,P2) orientation.
        r = round_cost_matrix(matrix, row_order=("D2", "D1"))
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.row_keys, ("D2", "D1"))
        self.assertEqual(r.matrix, ((0, 1), (1, 0)))
        oracle = brute_force_best(matrix, row_order=("D2", "D1"))
        self.assertEqual(r.matrix, oracle[0])


class TestConstraintsAndOracle(unittest.TestCase):
    def test_fixed_row_total_forces_choice(self):
        matrix = {
            "D1": {"P1": "0.6", "P2": "0.6"},
            "D2": {"P1": "0.6", "P2": "0.6"},
        }
        r = round_cost_matrix(matrix, fixed_row_totals={"D1": 1})
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.row_totals["D1"], 1)
        # Lex prefers the first cell (D1,P1) to stay at floor 0.
        self.assertEqual(r.matrix[0], (0, 1))
        assert_matches_oracle(
            self, r, matrix, fixed_row_totals={"D1": 1}
        )

    def test_fixed_col_and_locks_combined(self):
        # Constraints are chosen consistently with the derived unique-ish
        # assignment ((1,0),(0,1),(2,0)); the brute-force oracle verifies it.
        matrix = {
            "D1": {"P1": "0.6", "P2": "0.4"},
            "D2": {"P1": "0.5", "P2": "0.5"},
            "D3": {"P1": "2.5", "P2": "0.3"},
        }
        kwargs = dict(
            fixed_row_totals={"D2": 1},
            fixed_col_totals={"P1": 3},
            locked={("D1", "P1"): 1, ("D3", "P2"): 0},
        )
        r = round_cost_matrix(matrix, **kwargs)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.row_totals["D2"], 1)
        self.assertEqual(r.col_totals["P1"], 3)
        self.assertEqual(r.values[("D1", "P1")], 1)
        self.assertEqual(r.values[("D3", "P2")], 0)
        self.assertEqual(r.matrix, ((1, 0), (0, 1), (2, 0)))
        assert_matches_oracle(self, r, matrix, **kwargs)

    def test_list_of_lists_input(self):
        data = [["0.6", "0.6"], ["-0.2", "0.5"]]
        r = round_cost_matrix(
            data,
            row_keys=["D1", "D2"],
            col_keys=["P1", "P2"],
            fixed_col_totals={"P1": 1},
        )
        self.assertTrue(r.ok, r.reason)
        assert_matches_oracle(
            self, r, data,
            row_keys=["D1", "D2"],
            col_keys=["P1", "P2"],
            fixed_col_totals={"P1": 1},
        )

    def test_records_relation_operator(self):
        records = [
            {"department": "D1", "resource_pool": "P1", "amount": "0.6"},
            {"department": "D1", "resource_pool": "P2", "amount": "0.6"},
            {"department": "D2", "resource_pool": "P1", "amount": "0.6"},
            {"department": "D2", "resource_pool": "P2", "amount": "0.6"},
        ]
        r = round_records(records)
        self.assertTrue(r.ok, r.reason)
        new_relation = r.to_records()
        self.assertEqual(len(new_relation), 4)
        self.assertEqual(set(new_relation[0].keys()),
                         {"department", "resource_pool", "amount_cents"})
        # All-ceil is optimal here (0.6 closer to 1) and margins allow it.
        self.assertTrue(all(rec["amount_cents"] == 1 for rec in new_relation))

        with self.assertRaises(ValueError):
            round_records(records + [records[0]])  # duplicate PK


class TestRandomizedOracle(unittest.TestCase):
    def test_many_random_small_instances_match_exhaustive_oracle(self):
        rng = random.Random(20261205)
        for trial in range(240):
            nR = rng.randint(1, 3)
            nC = rng.randint(1, 3)
            R = [f"D{i}" for i in range(nR)]
            C = [f"P{j}" for j in range(nC)]
            matrix = {}
            for i, r in enumerate(R):
                matrix[r] = {}
                for j, c in enumerate(C):
                    if rng.random() < 0.15:
                        matrix[r][c] = rng.randint(-4, 4)
                    else:
                        den = rng.choice([2, 3, 4, 5, 6, 8, 10, 12, 20])
                        num = rng.randint(1, den - 1)
                        sign = -1 if rng.random() < 0.35 else 1
                        matrix[r][c] = f"{sign * num}/{den}" if rng.random() < 0.5 \
                            else Fraction(sign * num, den)

            kwargs = {}
            # Random finalized totals (sometimes impossible -> conflict path).
            if rng.random() < 0.6:
                kwargs["fixed_row_totals"] = {
                    r: rng.randint(-4, nC + 2) for r in rng.sample(R, rng.randint(1, nR))
                }
            if rng.random() < 0.6:
                kwargs["fixed_col_totals"] = {
                    c: rng.randint(-4, nR + 2) for c in rng.sample(C, rng.randint(1, nC))
                }
            if rng.random() < 0.7:
                locks = {}
                for _ in range(rng.randint(1, min(3, nR * nC))):
                    i, j = rng.randrange(nR), rng.randrange(nC)
                    exact = to_fraction(matrix[R[i]][C[j]])
                    lo = exact.numerator // exact.denominator
                    if exact.denominator == 1:
                        lv = lo
                    else:
                        lv = lo + rng.randint(0, 1)
                    locks[(R[i], C[j])] = lv
                kwargs["locked"] = locks

            r = round_cost_matrix(matrix, **kwargs)
            oracle = brute_force_best(matrix, **kwargs)
            if oracle is None:
                self.assertFalse(
                    r.ok,
                    msg=f"trial {trial}: expected infeasible, got {r.matrix} "
                        f"reason={r.reason}",
                )
                self.assertGreaterEqual(len(r.conflicts), 2)
                for item in r.conflicts:
                    self.assertTrue(item.message)
                    self.assertIsInstance(item.limits, dict)
            else:
                best_matrix, best_err, _lex = oracle
                self.assertTrue(r.ok, msg=f"trial {trial}: {r.reason}")
                self.assertEqual(
                    r.matrix, best_matrix,
                    msg=f"trial {trial} mismatch\nmatrix={matrix}\nkwargs={kwargs}\n"
                        f"got={r.matrix} want={best_matrix}\n"
                        f"err got={r.total_abs_error} want={best_err}",
                )
                self.assertEqual(r.total_abs_error, best_err)


class TestFourByFourExhaustive(unittest.TestCase):
    def test_seeded_4x4_cases_match_full_enumeration(self):
        rng = random.Random(424242)
        for trial in range(4):
            nR = nC = 4
            R = [f"D{i}" for i in range(nR)]
            C = [f"P{j}" for j in range(nC)]
            matrix = {
                r: {c: Fraction(rng.randint(-5, 5), rng.choice([2, 3, 4, 5, 8]))
                    for c in C}
                for r in R
            }
            kwargs = {}
            if trial % 2 == 0:
                kwargs["fixed_row_totals"] = {
                    R[0]: sum(matrix[R[0]][c] for c in C).numerator
                    // sum(matrix[R[0]][c] for c in C).denominator
                }
            if trial % 2 == 1:
                kwargs["locked"] = {
                    (R[2], C[3]): matrix[R[2]][C[3]].numerator
                    // matrix[R[2]][C[3]].denominator,
                }
            r = round_cost_matrix(matrix, **kwargs)
            oracle = brute_force_best(matrix, **kwargs)
            self.assertIsNotNone(oracle, msg=f"trial {trial} unexpectedly infeasible")
            self.assertTrue(r.ok, r.reason)
            self.assertEqual(r.matrix, oracle[0], msg=f"4x4 trial {trial} mismatch")
            self.assertEqual(r.total_abs_error, oracle[1])


class TestPerformanceAndStability(unittest.TestCase):
    def test_24x24_synthetic_runs_fast_and_conserves(self):
        rng = random.Random(99)
        nR, nC = 24, 24
        R = [f"DEPT{i:03d}" for i in range(nR)]
        C = [f"POOL{j:03d}" for j in range(nC)]
        matrix = {
            r: {c: Fraction(rng.randint(-999, 999), rng.choice([2, 4, 5, 10, 100]))
                for c in C}
            for r in R
        }
        # Pin R[0] to the lower adjacent integer of its exact total and
        # C[0] to the upper adjacent integer (always individually reachable).
        exact_r0 = sum(matrix[R[0]][c] for c in C)
        row_target = exact_r0.numerator // exact_r0.denominator
        exact_c0 = sum(matrix[r][C[0]] for r in R)
        col_lo = exact_c0.numerator // exact_c0.denominator
        col_target = col_lo if exact_c0.denominator == 1 else col_lo + 1
        lock_i, lock_j = 1, 1
        lock_exact = matrix[R[lock_i]][C[lock_j]]
        lock_value = lock_exact.numerator // lock_exact.denominator  # floor
        kwargs = dict(
            fixed_row_totals={R[0]: row_target},
            fixed_col_totals={C[0]: col_target},
            locked={(R[lock_i], C[lock_j]): lock_value},
        )
        start = time.perf_counter()
        r1 = round_cost_matrix(matrix, **kwargs)
        elapsed = time.perf_counter() - start
        self.assertTrue(r1.ok, r1.reason)
        self.assertLess(elapsed, 30.0, f"too slow: {elapsed:.2f}s")
        r2 = round_cost_matrix(matrix, **kwargs)
        self.assertEqual(r1.matrix, r2.matrix)
        self.assertEqual(r1.total_abs_error, r2.total_abs_error)
        flat = [v for row in r1.matrix for v in row]
        self.assertEqual(sum(flat), sum(r1.row_totals.values()))
        self.assertEqual(sum(flat), sum(r1.col_totals.values()))
        # Constraints actually hold.
        self.assertEqual(r1.row_totals[R[0]], row_target)
        self.assertEqual(r1.col_totals[C[0]], col_target)
        self.assertEqual(r1.values[(R[lock_i], C[lock_j])], lock_value)
        # Optimality certificate from the solver's residual condition.
        self.assertTrue(r1.diagnostics["no_negative_residual_cycle"])
        print(f"\n24x24 solved in {elapsed:.3f}s, "
              f"cycle cancellations={r1.diagnostics['cycle_cancellations']}, "
              f"error={r1.total_abs_error}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
