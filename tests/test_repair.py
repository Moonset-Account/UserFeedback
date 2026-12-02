"""Tests for the repair planner: minimum rewritten-cell cost, band and move
operations, combination search, and an exhaustive brute-force oracle on a tiny
layout."""

import itertools
import os
import sys
import unittest
from fractions import Fraction as F

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from atlas_guard.fixtures import (  # noqa: E402
    canonical_acceptance_layout,
    clean_layout,
    cross_tenant_unrepairable_layout,
    move_block_layout,
)
from atlas_guard.geometry import Affine2D, Rect  # noqa: E402
from atlas_guard.model import (  # noqa: E402
    FreeRect,
    Layout,
    LevelSpec,
    Placement,
    SampleSpec,
)
from atlas_guard.repair import (  # noqa: E402
    generate_candidates,
    simulate,
    solve_repair,
)
from atlas_guard.verify import verify_layout  # noqa: E402


class CanonicalRepairTests(unittest.TestCase):
    def setUp(self):
        self.layout = canonical_acceptance_layout()
        self.report = verify_layout(self.layout)
        self.plan = solve_repair(self.layout, self.report)

    def test_plan_is_feasible_and_optimal_cost_four(self):
        self.assertTrue(self.plan.feasible, msg=self.plan.message)
        self.assertEqual(self.plan.cost, 4)  # 2x2 gap band = 4 rewritten cells
        self.assertEqual(len(self.plan.actions), 1)
        action = self.plan.actions[0]
        self.assertEqual(action.kind, "band_copy")
        self.assertEqual(action.texture_id, "public_a")
        self.assertEqual(action.level, 1)
        self.assertEqual(action.dest, Rect(2, 0, 2, 2))
        self.assertEqual(action.cost, 4)

    def test_repaired_layout_verifies_clean_independently(self):
        repaired = simulate(self.layout, self.plan.actions)
        self.assertIsNotNone(repaired)
        after = verify_layout(repaired)
        self.assertEqual(after.findings, [])
        self.assertEqual(self.plan.report_after.findings, [])

    def test_cost_equals_written_cells(self):
        self.assertEqual(
            self.plan.cost,
            sum(a.cost for a in self.plan.actions),
        )
        self.assertEqual(
            self.plan.cost,
            sum(len(a.written_cells()) for a in self.plan.actions),
        )

    def test_no_cheaper_candidate_subset_is_feasible(self):
        """Independent optimality check against every cheaper candidate set."""
        candidates = generate_candidates(self.layout, self.report)
        n = len(candidates)
        cheaper_feasible = []
        for mask in range(1 << n):
            chosen = [candidates[i] for i in range(n) if mask & (1 << i)]
            cost = sum(a.cost for a in chosen)
            if cost >= self.plan.cost:
                continue
            repaired = simulate(self.layout, chosen)
            if repaired is None:
                continue
            if not verify_layout(repaired).findings:
                cheaper_feasible.append((mask, cost))
        self.assertEqual(cheaper_feasible, [])
        self.assertTrue(self.plan.exhaustive)

    def test_plan_serializes(self):
        import json
        payload = json.dumps(self.plan.to_dict(), ensure_ascii=False)
        decoded = json.loads(payload)
        self.assertEqual(decoded["cost"], 4)
        self.assertEqual(decoded["actions"][0]["dest"]["w"], 2)


class CleanAndInfeasibleTests(unittest.TestCase):
    def test_clean_layout_needs_zero_rewrites(self):
        plan = solve_repair(clean_layout())
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.cost, 0)
        self.assertEqual(plan.actions, [])
        self.assertIsNotNone(plan.report_after)
        self.assertEqual(plan.report_after.findings, [])

    def test_cross_tenant_without_free_rects_is_infeasible(self):
        layout = cross_tenant_unrepairable_layout()
        report = verify_layout(layout)
        plan = solve_repair(layout, report)
        self.assertFalse(plan.feasible)
        self.assertEqual(plan.actions, [])
        self.assertIsNone(plan.report_after)
        self.assertIn("候选", plan.message)


class MoveBlockTests(unittest.TestCase):
    def test_move_candidate_exists_and_alone_repairs(self):
        layout = move_block_layout()
        report = verify_layout(layout)
        candidates = generate_candidates(layout, report)
        moves = [c for c in candidates if c.kind == "move_block"]
        target = Rect(4, 0, 2, 2)
        self.assertTrue(any(c.target == target and c.cost == 4 for c in moves))
        move = next(c for c in moves if c.target == target)
        repaired = simulate(layout, [move])
        self.assertIsNotNone(repaired)
        after = verify_layout(repaired)
        self.assertEqual(after.findings, [], msg=after.render_text())

    def test_solver_finds_minimum_cost_for_move_fixture(self):
        layout = move_block_layout()
        plan = solve_repair(layout)
        self.assertTrue(plan.feasible, msg=plan.message)
        self.assertEqual(plan.cost, 4)
        self.assertEqual(plan.report_after.findings, [])
        # The optimum may be a full-strip band or the block move; both are
        # accepted as long as cost is minimal and the repaired layout is clean.
        self.assertTrue(
            all(a.kind in ("band_copy", "move_block") for a in plan.actions)
        )


class TwoBandCombinationTests(unittest.TestCase):
    """Two separate 1-wide free columns require two thickness-1 edge bands."""

    def build(self):
        levels = [LevelSpec(0, 2, 2), LevelSpec(1, 5, 2)]
        placements = [
            Placement("public_a", "tenant-a", 0, Rect(0, 0, 2, 2), "direct"),
            Placement("public_a", "tenant-a", 1, Rect(0, 0, 2, 2), "direct"),
        ]
        free = [
            FreeRect("free-col-2", 1, Rect(2, 0, 1, 2)),
            FreeRect("free-col-3", 1, Rect(3, 0, 1, 2)),
        ]
        bad_map = Affine2D.create(a=4, b=0, e="-1/2", c=0, d=2, f="-1/2")
        sample = SampleSpec("s", "public_a", ("3/4", "1/2"), maps={0: Affine2D.uv_center_map(Rect(0, 0, 2, 2)), 1: bad_map})
        return Layout(levels, placements, [sample], free, name="two-bands")

    def test_single_band_insufficient_combination_optimal(self):
        layout = self.build()
        report = verify_layout(layout)
        self.assertEqual(len(report.findings), 4)
        plan = solve_repair(layout, report)
        self.assertTrue(plan.feasible, msg=plan.message)
        self.assertEqual(plan.cost, 4)
        self.assertEqual(len(plan.actions), 2)
        self.assertEqual(plan.report_after.findings, [])
        dests = sorted(
            (a.dest for a in plan.actions if a.kind == "band_copy"),
            key=lambda r: (r.x, r.y, r.w, r.h),
        )
        self.assertEqual(dests, [Rect(2, 0, 1, 2), Rect(3, 0, 1, 2)])


class TinyExhaustiveOracleTests(unittest.TestCase):
    """A 3x1 atlas where one boundary sample reads the adjacent free cell.

    The candidate set is tiny enough to enumerate every subset and compare
    the solver's optimum against an independent brute-force oracle.
    """

    def build(self):
        levels = [LevelSpec(0, 3, 1)]
        placements = [Placement("a", "ta", 0, Rect(0, 0, 1, 1), "direct")]
        free = [FreeRect("f1", 0, Rect(1, 0, 2, 1))]
        aff = Affine2D.create(a=1, b=0, e="-1/2", c=0, d=1, f="-1/2")
        sample = SampleSpec("s", "a", (1, F(1, 2)), maps={0: aff})
        return Layout(levels, placements, [sample], free, name="tiny")

    def test_initial_finding_is_one_free_cell(self):
        report = verify_layout(self.build())
        self.assertEqual(len(report.findings), 1)
        self.assertEqual(report.findings[0].cell, (1, 0))
        self.assertEqual(report.findings[0].kind, "uninitialized")

    def test_solver_matches_exhaustive_oracle(self):
        layout = self.build()
        report = verify_layout(layout)
        candidates = generate_candidates(layout, report)
        self.assertLessEqual(len(candidates), 8)

        oracle_best = None
        for r in range(len(candidates) + 1):
            for subset in itertools.combinations(candidates, r):
                repaired = simulate(layout, list(subset))
                if repaired is None:
                    continue
                if verify_layout(repaired).findings:
                    continue
                cost = sum(a.cost for a in subset)
                if oracle_best is None or cost < oracle_best:
                    oracle_best = cost
        self.assertEqual(oracle_best, 1)

        plan = solve_repair(layout, report)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.cost, oracle_best)
        self.assertEqual(len(plan.actions), 1)
        self.assertEqual(plan.actions[0].kind, "band_copy")
        self.assertEqual(plan.actions[0].dest, Rect(1, 0, 1, 1))
        self.assertEqual(plan.report_after.findings, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
