"""Tests for infeasibility diagnosis: lock-induced conflicts and the
minimal set of mutually conflicting marginal limits returned for reconciliation."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cents_rounding import round_cost_matrix  # noqa: E402
from cents_rounding.core import _normalize_inputs  # noqa: E402
from support import brute_force_best  # noqa: E402


class TestLockInducedConflict(unittest.TestCase):
    def test_one_lock_against_finalized_totals_returns_conflict_set(self):
        matrix = {"D1": {"P1": "0.6"}}
        kwargs = dict(
            fixed_row_totals={"D1": 1},
            fixed_col_totals={"P1": 1},
            locked={("D1", "P1"): 0},
        )
        # Independent exhaustive oracle confirms the request is infeasible.
        self.assertIsNone(brute_force_best(matrix, **kwargs))

        r = round_cost_matrix(matrix, **kwargs)
        self.assertFalse(r.ok)
        self.assertEqual(r.matrix, None)
        self.assertTrue(r.reason)
        # A set of mutually conflicting marginal limits, not a bare error.
        self.assertGreaterEqual(len(r.conflicts), 2)
        kinds = {c.kind for c in r.conflicts}
        self.assertIn("locked_cell", kinds)
        self.assertTrue(kinds & {"fixed_row_total", "fixed_col_total"})
        for item in r.conflicts:
            self.assertTrue(item.cid)
            self.assertTrue(item.message)
            self.assertIsInstance(item.limits, dict)
            self.assertTrue(item.to_dict())

        # The diagnosis records the deletion-based minimal core.
        diag = r.diagnostics
        self.assertEqual(diag["method"], "deletion_minimal_unsat_core")
        core_cids = diag["core_cids"]
        self.assertIn("lock:('D1','P1')", core_cids)
        self.assertTrue(any(cid.startswith("row:") or cid.startswith("col:")
                            for cid in core_cids))
        # Core must be inclusion-minimal: every core member is named.
        self.assertEqual(len(core_cids), len(set(core_cids)))

        # Same request is deterministic.
        r2 = round_cost_matrix(matrix, **kwargs)
        self.assertEqual([c.cid for c in r2.conflicts],
                         [c.cid for c in r.conflicts])
        self.assertEqual(r2.reason, r.reason)

        # Removing the triggering lock makes the same totals feasible and
        # yields the unique optimal rounding (ceil 0.6 -> 1).
        ok = round_cost_matrix(
            matrix,
            fixed_row_totals={"D1": 1},
            fixed_col_totals={"P1": 1},
        )
        self.assertTrue(ok.ok, ok.reason)
        self.assertEqual(ok.matrix, ((1,),))
        self.assertEqual(ok.row_totals, {"D1": 1})
        self.assertEqual(ok.col_totals, {"P1": 1})

    def test_lock_value_outside_adjacent_range_is_reported_as_pair(self):
        r = round_cost_matrix({"D1": {"P1": "0.6"}},
                              locked={("D1", "P1"): 5})
        self.assertFalse(r.ok)
        kinds = [c.kind for c in r.conflicts]
        self.assertIn("locked_cell", kinds)
        self.assertIn("cell_adjacent_margin", kinds)
        cell_item = next(c for c in r.conflicts if c.kind == "cell_adjacent_margin")
        self.assertEqual(cell_item.limits["adjacent_cell_cents"], [0, 1])
        lock_item = next(c for c in r.conflicts if c.kind == "locked_cell")
        self.assertEqual(lock_item.limits["locked_value_cents"], 5)

    def test_lock_on_integer_cell_must_equal_exact_value(self):
        r = round_cost_matrix({"D1": {"P1": "-3"}},
                              locked={("D1", "P1"): 3})
        self.assertFalse(r.ok)
        self.assertTrue(any(c.kind == "cell_adjacent_margin" for c in r.conflicts))
        cell_item = next(c for c in r.conflicts if c.kind == "cell_adjacent_margin")
        self.assertEqual(cell_item.limits["adjacent_cell_cents"], [-3])

    def test_fixed_total_out_of_reachable_envelope(self):
        matrix = {"D1": {"P1": "0.6", "P2": "0.6"}}
        r = round_cost_matrix(matrix, fixed_row_totals={"D1": 9})
        self.assertFalse(r.ok)
        kinds = {c.kind for c in r.conflicts}
        self.assertIn("fixed_row_total", kinds)
        self.assertIn("row_cell_margin_envelope", kinds)
        envelope = next(c for c in r.conflicts
                        if c.kind == "row_cell_margin_envelope")
        self.assertEqual(envelope.limits["reachable_total_range_cents"], [0, 2])

        rc = round_cost_matrix(matrix, fixed_col_totals={"P1": 9})
        self.assertFalse(rc.ok)
        self.assertIn("col_cell_margin_envelope",
                      {c.kind for c in rc.conflicts})

    def test_conflict_with_negative_totals(self):
        # Negative exact cell -0.2 has adjacent {-1, 0}; locking it to the
        # floor (-1) while the column is pinned to 0 is contradictory.
        matrix = {"D1": {"P1": "-0.2"}}
        kwargs = dict(
            fixed_col_totals={"P1": 0},
            locked={("D1", "P1"): -1},
        )
        self.assertIsNone(brute_force_best(matrix, **kwargs))
        r = round_cost_matrix(matrix, **kwargs)
        self.assertFalse(r.ok)
        self.assertIn("locked_cell", {c.kind for c in r.conflicts})
        self.assertTrue(any(c.kind == "fixed_col_total" for c in r.conflicts))

        # Without the bad lock the column total 0 is met by rounding -0.2 to 0
        # (the ceil), which is also the cheaper choice (error 0.2 vs 0.8).
        ok = round_cost_matrix(matrix, fixed_col_totals={"P1": 0})
        self.assertTrue(ok.ok, ok.reason)
        self.assertEqual(ok.matrix, ((0,),))


class TestConflictCoreProperties(unittest.TestCase):
    def test_random_infeasible_requests_always_get_core(self):
        import random
        from fractions import Fraction
        rng = random.Random(777)
        seen_infeasible = 0
        for trial in range(120):
            nR, nC = rng.randint(1, 3), rng.randint(1, 3)
            R = [f"D{i}" for i in range(nR)]
            C = [f"P{j}" for j in range(nC)]
            matrix = {
                r: {c: Fraction(rng.randint(-3, 3), rng.choice([2, 3, 5]))
                    for c in C}
                for r in R
            }
            kwargs = {}
            # Deliberately aggressive fixed totals and locks create conflicts.
            if rng.random() < 0.8:
                kwargs["fixed_row_totals"] = {
                    r: rng.choice([-6, -5, 0, 5, 6, 9]) for r in R
                }
            if rng.random() < 0.8:
                kwargs["fixed_col_totals"] = {
                    c: rng.choice([-6, -5, 0, 5, 6, 9]) for c in C
                }
            if rng.random() < 0.8:
                locks = {}
                for _ in range(rng.randint(1, 2)):
                    i, j = rng.randrange(nR), rng.randrange(nC)
                    locks[(R[i], C[j])] = rng.choice([-9, -2, -1, 0, 1, 2, 9])
                kwargs["locked"] = locks

            oracle = brute_force_best(matrix, **kwargs)
            r = round_cost_matrix(matrix, **kwargs)
            if oracle is None:
                seen_infeasible += 1
                self.assertFalse(r.ok)
                self.assertGreaterEqual(len(r.conflicts), 2)
                # Every conflict item carries enough numeric limit to reconcile.
                for item in r.conflicts:
                    self.assertTrue(item.message)
                    self.assertNotEqual(item.kind, "")
            else:
                self.assertTrue(r.ok, msg=f"trial {trial}: {r.reason}")
                self.assertEqual(r.matrix, oracle[0])
        self.assertGreater(seen_infeasible, 10,
                           "expected the random stress to hit conflicts")


class TestMusCoreMinimality(unittest.TestCase):
    """The reported core must itself be infeasible and every member essential."""

    CASES = [
        (
            {"D1": {"P1": "0.6"}},
            dict(
                fixed_row_totals={"D1": 1},
                fixed_col_totals={"P1": 1},
                locked={("D1", "P1"): 0},
            ),
        ),
        (
            {"D1": {"P1": "0.6", "P2": "0.6"},
             "D2": {"P1": "0.6", "P2": "0.6"}},
            dict(
                fixed_row_totals={"D1": 0},
                fixed_col_totals={"P1": 2},
                locked={("D1", "P1"): 1},
            ),
        ),
        (
            {"D1": {"P1": "-0.2"}},
            dict(fixed_col_totals={"P1": 0}, locked={("D1", "P1"): -1}),
        ),
    ]

    def test_core_is_infeasible_and_inclusion_minimal(self):
        for case_idx, (matrix, kwargs) in enumerate(self.CASES):
            with self.subTest(case=case_idx):
                model, _R, _C, _fr, _fc, _lk = _normalize_inputs(
                    matrix, None, None, None, None,
                    kwargs.get("fixed_row_totals"),
                    kwargs.get("fixed_col_totals"),
                    kwargs.get("locked"),
                )
                core, diag = model.minimal_conflict_core()
                cids = diag["core_cids"]
                self.assertGreaterEqual(len(cids), 2)
                # The core alone is infeasible...
                self.assertFalse(model.is_feasible(set(cids)))
                self.assertFalse(diag["core_feasible"])
                # ...and dropping any single member restores feasibility,
                # i.e. the set is a genuine minimal conflicting core.
                for cid in cids:
                    self.assertTrue(
                        model.is_feasible(set(cids) - {cid}),
                        msg=f"core member {cid} is redundant",
                    )
                # The public result exposes the same core and items.
                result = round_cost_matrix(matrix, **kwargs)
                self.assertFalse(result.ok)
                self.assertEqual(
                    [c.cid for c in result.conflicts],
                    [c.cid for c in core],
                )
                self.assertEqual(result.diagnostics["core_cids"], cids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
