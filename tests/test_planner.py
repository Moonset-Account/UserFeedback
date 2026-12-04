"""End-to-end planner tests: optimization, the remote-view trap, interleaving,
determinism, serialization and the command-line entry point."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from matrix_chain_planner import (
    NoFeasiblePlanError,
    best_for_split_tree,
    build_mac_optimal_trees,
    enumerate_plans,
    find_plan,
    iter_split_trees,
    plan_chain,
    render_parenthesization,
)
from matrix_chain_planner.scenarios import (
    interleaving_chain_request,
    order_contrast_request,
    remote_view_trap_request,
)

ROOT = Path(__file__).resolve().parents[1]
LABELS4 = ["A0", "A1", "A2", "A3"]
LABELS5 = ["A0", "A1", "A2", "A3", "A4"]


class RemoteViewTrapTests(unittest.TestCase):
    """The headline required case: MAC-optimal trees are memory-infeasible
    because the endpoint transpose alias B0 is retained to a late step."""

    def setUp(self) -> None:
        self.request = remote_view_trap_request(memory_cap=45)

    def test_mac_optimal_parenthesizations_exceed_cap(self) -> None:
        opt_trees = build_mac_optimal_trees(self.request.dims)
        self.assertEqual(len(opt_trees), 2)
        rendered = {render_parenthesization(t, LABELS4) for t in opt_trees}
        self.assertEqual(
            rendered,
            {"(A0*(A1*(A2*A3)))", "(((A0*A1)*A2)*A3)"},
        )
        for tree in opt_trees:
            best_feasible, best_overall = best_for_split_tree(self.request, tree)
            self.assertIsNone(best_feasible, "MAC-optimal tree must not fit cap 45")
            self.assertIsNotNone(best_overall)
            # The cheapest schedule for this tree still needs peak 46.
            self.assertEqual(best_overall.peak_memory, 46)
            self.assertEqual(best_overall.total_macs, 72)
            self.assertFalse(best_overall.feasible)

            # The shared remote buffer B0 (A0 and A3 transpose views) is read
            # at the early endpoint merge and again at the final root step, so
            # its last reference is released only at segment 3 of 3 actions.
            b0 = next(b for b in best_overall.memory_table.lifecycle
                      if b.buffer_id == "B0")
            self.assertEqual(b0.size, 6)
            self.assertEqual(b0.read_segments, (1, 3))
            self.assertEqual(b0.death_segment, 3)

    def test_planner_picks_higher_mac_but_feasible_plan(self) -> None:
        result = find_plan(self.request)
        self.assertEqual(result.status, "optimal")
        self.assertIsNotNone(result.plan)
        plan = result.plan

        self.assertEqual(plan.parenthesization, "(A0*((A1*A2)*A3))")
        self.assertEqual(plan.total_macs, 75)          # 72 is the MAC optimum
        self.assertEqual(plan.total_copy_elements, 0)  # layout choices avoid copies
        self.assertEqual(plan.cost, 75.0)
        self.assertEqual(plan.peak_memory, 45)        # exactly the cap (inclusive)
        self.assertTrue(plan.feasible)

        # Per-step layouts: the A3 transpose view is consumed as F (column
        # major) by the [1,4) kernel while all other operands/outputs are C.
        mul_layouts = [
            (s.a_layout.value, s.b_layout.value, s.out_layout.value)
            for s in plan.steps if s.kind == "mul"
        ]
        self.assertEqual(mul_layouts, [("C", "C", "C"), ("C", "F", "C"), ("C", "C", "C")])
        self.assertEqual([s.kind for s in plan.steps], ["mul", "mul", "mul"])

        # Exact segment trajectory, independently replayable.
        table = plan.memory_table
        table.verify()
        self.assertTrue(table.replay().matches(table))
        self.assertEqual(
            [seg.peak_in_segment for seg in table.segments],
            [36, 45, 21, 16, 4],
        )
        self.assertEqual(
            [seg.live_after for seg in table.segments],
            [36, 15, 12, 4, 0],
        )
        b0 = next(b for b in table.lifecycle if b.buffer_id == "B0")
        self.assertEqual((b0.born_segment, b0.death_segment), (0, 3))
        self.assertEqual(b0.read_segments, (2, 3))
        # Segment 1 merges the two large middle matrices and releases B1/B2.
        seg1 = table.segments[1]
        self.assertEqual(seg1.step_id, "mul[1,3)")
        self.assertEqual(sorted(d.buffer_id for d in seg1.died), ["B1", "B2"])

    def test_selection_matches_exhaustive_sort(self) -> None:
        result = find_plan(self.request)
        all_plans = enumerate_plans(self.request)
        feasible = [p for p in all_plans if p.feasible]
        self.assertTrue(feasible)
        expected_key = min(
            (p.cost, p.peak_memory, p.candidate_key) for p in feasible
        )
        self.assertEqual(
            (result.plan.cost, result.plan.peak_memory, result.plan.candidate_key),
            expected_key,
        )
        # Cost-first: no feasible candidate has cost below 75.
        self.assertGreaterEqual(min(p.cost for p in feasible), 75.0)
        # Global search diagnostics see the unconstrained MAC optimum / peak.
        self.assertEqual(result.min_cost_all, 72.0)
        self.assertEqual(result.min_peak_all, 45)
        self.assertEqual(result.evaluated, len(all_plans))

    def test_cap_one_below_is_infeasible_and_raises(self) -> None:
        tight = remote_view_trap_request(memory_cap=44)
        result = find_plan(tight)
        self.assertEqual(result.status, "infeasible")
        self.assertIsNone(result.plan)
        self.assertEqual(result.min_peak_all, 45)
        self.assertIn("44", result.diagnostics)
        with self.assertRaises(NoFeasiblePlanError) as ctx:
            plan_chain(tight)
        self.assertEqual(ctx.exception.result.status, "infeasible")

    def test_plan_chain_happy_path_matches_readme_example(self) -> None:
        plan = plan_chain(self.request)
        self.assertEqual(plan.parenthesization, "(A0*((A1*A2)*A3))")
        self.assertEqual((plan.total_macs, plan.total_copy_elements, plan.peak_memory),
                         (75, 0, 45))
        self.assertTrue(plan.memory_table.replay().matches(plan.memory_table))
        json.loads(json.dumps(plan.to_dict()))


class FiveMatrixInterleavingTests(unittest.TestCase):
    """n=5 chain with an endpoint alias and a tighter interleaving boundary."""

    def test_inclusive_boundary_and_opt_tree_exclusion(self) -> None:
        request = interleaving_chain_request(memory_cap=51)
        result = find_plan(request)
        self.assertEqual(result.status, "optimal", result.diagnostics)
        plan = result.plan
        self.assertEqual(plan.parenthesization, "((A0*A1)*((A2*A3)*A4))")
        self.assertEqual(plan.total_macs, 93)
        self.assertEqual(plan.peak_memory, 51)
        self.assertTrue(plan.feasible)

        table = plan.memory_table
        table.verify()
        self.assertEqual(
            [seg.peak_in_segment for seg in table.segments],
            [45, 51, 51, 27, 16, 4],
        )
        self.assertEqual(
            [seg.live_after for seg in table.segments],
            [45, 42, 21, 12, 4, 0],
        )
        b0 = next(b for b in table.lifecycle if b.buffer_id == "B0")
        # B0 is read at seg1 (A0) and seg3 (the A4 transpose view) and is
        # released right after seg3 -- before the root multiplication.
        self.assertEqual(b0.read_segments, (1, 3))
        self.assertEqual(b0.death_segment, 3)

        # All three MAC-optimal (cost 90) parenthesizations need peak >= 52.
        for tree in build_mac_optimal_trees(request.dims):
            bf, bo = best_for_split_tree(request, tree)
            self.assertIsNone(bf)
            self.assertGreaterEqual(bo.peak_memory, 52)

        tight = interleaving_chain_request(memory_cap=50)
        bad = find_plan(tight)
        self.assertEqual(bad.status, "infeasible")
        self.assertEqual(bad.min_peak_all, 51)


class ChildOrderTests(unittest.TestCase):
    def test_both_root_orders_are_explored_and_reflected_in_table(self) -> None:
        request = order_contrast_request()
        balanced = next(
            t for t in iter_split_trees(4)
            if render_parenthesization(t, LABELS4) == "((A0*A1)*(A2*A3))"
        )
        all_plans = enumerate_plans(request)
        # Restrict to the balanced parenthesization.
        balanced_plans = [
            p for p in all_plans
            if p.parenthesization == "((A0*A1)*(A2*A3))"
        ]
        self.assertEqual(len(balanced_plans), 8)  # 3 internal nodes x 2 orders...
        by_root_order = {True: [], False: []}
        for p in balanced_plans:
            by_root_order[p.choice.left_first].append(p)
        self.assertEqual(len(by_root_order[True]), 4)
        self.assertEqual(len(by_root_order[False]), 4)

        left_first_best = min(by_root_order[True], key=lambda p: (p.peak_memory, p.cost))
        right_first_best = min(by_root_order[False], key=lambda p: (p.peak_memory, p.cost))
        # Symmetric chain: both orders reach the same peak 46, but the action
        # order and the segment at which each endpoint merge happens swap.
        self.assertEqual(left_first_best.peak_memory, 46)
        self.assertEqual(right_first_best.peak_memory, 46)
        self.assertEqual(left_first_best.steps[0].step_id, "mul[0,2)")
        self.assertEqual(right_first_best.steps[0].step_id, "mul[2,4)")
        for plan in (left_first_best, right_first_best):
            b0 = next(b for b in plan.memory_table.lifecycle if b.buffer_id == "B0")
            # Both endpoint views are consumed in the two subtree steps; the
            # shared buffer dies after segment 2 (before the root at segment 3).
            self.assertEqual(b0.read_segments, (1, 2))
            self.assertEqual(b0.death_segment, 2)
            plan.memory_table.verify()


class SerializationAndDeterminismTests(unittest.TestCase):
    def test_dict_is_json_serializable_and_deterministic(self) -> None:
        request = remote_view_trap_request(memory_cap=45)
        first = find_plan(request)
        second = find_plan(request)
        self.assertEqual(first.plan.to_dict(), second.plan.to_dict())
        payload = json.dumps(first.plan.to_dict())
        restored = json.loads(payload)
        self.assertEqual(restored["parenthesization"], "(A0*((A1*A2)*A3))")
        self.assertEqual(restored["peak_memory"], 45)
        self.assertEqual(len(restored["memory_table"]["segments"]), 5)
        result_payload = json.loads(json.dumps(first.to_dict()))
        self.assertEqual(result_payload["status"], "optimal")
        self.assertIn("segments", result_payload["plan"]["memory_table"])

    def test_render_report_contains_table_sections(self) -> None:
        plan = find_plan(remote_view_trap_request(memory_cap=45)).plan
        report = plan.render()
        self.assertIn("MATRIX CHAIN PLAN", report)
        self.assertIn("Buffer birth/death table", report)
        self.assertIn("B0", report)
        self.assertIn("(A0*((A1*A2)*A3))", report)


class CliTests(unittest.TestCase):
    def test_module_demo_runs_and_self_checks(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "matrix_chain_planner", "--cap", "45"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("MATRIX CHAIN PLAN", proc.stdout)
        self.assertIn("memory table replay consistent: True", proc.stdout)
        self.assertIn("cap=44 -> status=infeasible", proc.stdout)


class CandidateLimitTests(unittest.TestCase):
    def test_max_candidates_marks_truncation(self) -> None:
        request = remote_view_trap_request(memory_cap=45)
        request = type(request)(
            request.matrices,
            kernels=request.kernels,
            memory_cap=request.memory_cap,
            weights=request.weights,
            buffer_sizes=request._buffer_sizes,  # type: ignore[attr-defined]
            max_candidates=5,
        )
        result = find_plan(request)
        self.assertTrue(result.candidates_truncated)
        self.assertLessEqual(result.evaluated, 7)


if __name__ == "__main__":
    unittest.main()
