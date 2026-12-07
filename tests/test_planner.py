"""Tests for the exact finite-slot recomputation planner and its traces."""

import json
import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from blocksolve import Component, SolverExecutor, greedy_plan, plan_recomputation
from blocksolve.errors import SlotCapacityError
from fixtures import (
    chain_system,
    diamond_system,
    recompute_system,
    random_scalar_system,
)
from oracle import brute_force_min_solves, legal_trace_invariants


class TestChainPlanner(unittest.TestCase):
    def test_chain_k2_optimal_three_solves_with_release_trace(self):
        sys = chain_system()
        plan = plan_recomputation(sys, [0], slots=2)
        self.assertTrue(plan.optimal)
        self.assertEqual(plan.min_solves, 3)
        self.assertEqual(plan.solve_count, 3)
        self.assertEqual(len(plan.steps), 3)
        # Canonical deterministic sequence for this tiny case.
        self.assertEqual(
            [(a.kind, a.block) for a in plan.actions],
            [("solve", 2), ("solve", 1), ("release", 2), ("solve", 0)],
        )
        problems = legal_trace_invariants(plan, sys)
        self.assertEqual(problems, [], msg="; ".join(problems))
        # Step 3 releases block 2 (no longer needed by block 0, whose only
        # direct dependency is block 1) and retains {0, 1}.
        last = plan.steps[-1]
        self.assertEqual(last.executed, 0)
        self.assertEqual(last.released, (2,))
        self.assertEqual(last.retained, (0, 1))
        self.assertEqual(last.resident_before, (1, 2))

    def test_chain_k3_no_recompute(self):
        sys = chain_system()
        plan = plan_recomputation(sys, [0], slots=3)
        self.assertEqual(plan.solve_count, 3)
        self.assertEqual(plan.release_count, 0)
        self.assertEqual([s.executed for s in plan.steps], [2, 1, 0])
        self.assertEqual(legal_trace_invariants(plan, sys), [])

    def test_k1_below_local_bound_raises(self):
        sys = chain_system()  # block 0 has one dependency -> needs 2 slots
        with self.assertRaises(SlotCapacityError) as ctx:
            plan_recomputation(sys, [0], slots=1)
        self.assertEqual(ctx.exception.slots, 1)
        self.assertGreaterEqual(ctx.exception.required_slots, 2)

    def test_invalid_slot_count(self):
        sys = chain_system()
        with self.assertRaises(ValueError):
            plan_recomputation(sys, [0], slots=0)
        with self.assertRaises(ValueError):
            plan_recomputation(sys, [0], slots=-2)


class TestRecomputeFixture(unittest.TestCase):
    def test_k3_requires_exactly_one_recompute_and_matches_oracle(self):
        sys = recompute_system()
        req = [0]
        plan = plan_recomputation(sys, req, slots=3)
        oracle = brute_force_min_solves(sys, req, 3)
        self.assertEqual(oracle, 6)
        self.assertEqual(plan.min_solves, 6)
        self.assertEqual(plan.solve_count, 6)
        # Five closure blocks; six solves => exactly one extra execution.
        counts = {}
        for step in plan.steps:
            counts[step.executed] = counts.get(step.executed, 0) + 1
        self.assertEqual(sum(counts.values()), 6)
        self.assertEqual(counts[3], 2)  # block 3 is recomputed
        self.assertEqual(legal_trace_invariants(plan, sys), [])
        # The recomputation step is the second solve of block 3.
        solve3_steps = [s for s in plan.steps if s.executed == 3]
        self.assertEqual(len(solve3_steps), 2)
        self.assertEqual(solve3_steps[1].step, 5)
        # At the recompute step the burst releases {2, 4} to free room while
        # block 3 itself has no dependencies.
        self.assertEqual(solve3_steps[1].released, (2, 4))
        self.assertEqual(solve3_steps[1].retained, (1, 3))

    def test_k4_each_block_once(self):
        sys = recompute_system()
        plan = plan_recomputation(sys, [0], slots=4)
        self.assertEqual(brute_force_min_solves(sys, [0], 4), 5)
        self.assertEqual(plan.solve_count, 5)
        self.assertEqual(plan.min_solves, 5)
        self.assertEqual(set(s.executed for s in plan.steps), set(range(5)))
        self.assertEqual(legal_trace_invariants(plan, sys), [])

    def test_output_block_recomputed_as_later_dependency(self):
        # Request block 3 as well: it is delivered at its first solve (step 1)
        # and recomputed at step 5 to serve block 0.
        sys = recompute_system()
        plan = plan_recomputation(sys, [0, 3], slots=3)
        self.assertEqual(plan.solve_count, 6)
        self.assertEqual(plan.steps[0].executed, 3)
        self.assertEqual(plan.steps[0].delivered_blocks, (3,))
        self.assertEqual(plan.steps[-1].executed, 0)
        self.assertEqual(plan.steps[-1].delivered_blocks, (0,))
        self.assertEqual(legal_trace_invariants(plan, sys), [])

    def test_plan_is_deterministic_and_json_serializable(self):
        sys = recompute_system()
        p1 = plan_recomputation(sys, [0], 3)
        p2 = plan_recomputation(sys, [0], 3)
        self.assertEqual(p1.to_dict(), p2.to_dict())
        payload = json.dumps(p1.to_dict())
        restored = json.loads(payload)
        self.assertEqual(restored["solve_count"], 6)
        self.assertEqual(len(restored["steps"]), 6)
        self.assertTrue(all(set(s) >= {"step", "executed", "released", "retained"}
                            for s in restored["steps"]))


class TestInfeasibleDiamond(unittest.TestCase):
    def test_k3_global_infeasible_even_with_recompute(self):
        sys = diamond_system()
        # Local fan-out bound is 3 (blocks 1 and 2 each depend on {3,4}).
        self.assertEqual(sys.minimum_slots_needed([0]), 3)
        oracle = brute_force_min_solves(sys, [0], 3)
        self.assertIsNone(oracle)
        with self.assertRaises(SlotCapacityError):
            plan_recomputation(sys, [0], slots=3)

    def test_k4_feasible_once_only(self):
        sys = diamond_system()
        plan = plan_recomputation(sys, [0], slots=4)
        self.assertEqual(brute_force_min_solves(sys, [0], 4), 5)
        self.assertEqual(plan.solve_count, 5)
        self.assertEqual(legal_trace_invariants(plan, sys), [])

    def test_k2_fails_local_bound(self):
        sys = diamond_system()
        with self.assertRaises(SlotCapacityError):
            plan_recomputation(sys, [0], slots=2)


class TestRandomOptimality(unittest.TestCase):
    def test_exact_matches_independent_oracle_on_seeded_systems(self):
        for seed in range(60):
            sys, req, _edges = random_scalar_system(seed, n=5, edge_prob=0.45)
            closure = sys.closure(req)
            need = max((len(sys.deps[i]) for i in closure), default=0) + 1
            for k in (need, need + 1):
                plan = plan_recomputation(sys, req, k, max_states=500_000)
                oracle = brute_force_min_solves(sys, req, k)
                self.assertIsNotNone(oracle, f"seed {seed} K {k} oracle infeasible")
                self.assertEqual(
                    plan.solve_count, oracle,
                    f"seed {seed} req {req} K {k}: "
                    f"planner {plan.solve_count} vs oracle {oracle}",
                )
                self.assertEqual(plan.min_solves, oracle)
                problems = legal_trace_invariants(plan, sys)
                self.assertEqual(problems, [], msg=f"seed {seed}: {problems}")

    def test_greedy_is_legal_and_never_better_than_exact(self):
        for seed in range(40):
            sys, req, _edges = random_scalar_system(seed + 1000, n=5, edge_prob=0.4)
            closure = sys.closure(req)
            need = max((len(sys.deps[i]) for i in closure), default=0) + 1
            for k in (need, need + 1):
                exact = plan_recomputation(sys, req, k)
                greedy = greedy_plan(sys, req, k)
                self.assertFalse(greedy.optimal)
                self.assertGreaterEqual(greedy.solve_count, exact.solve_count)
                problems = legal_trace_invariants(greedy, sys)
                self.assertEqual(problems, [], msg=f"greedy seed {seed}: {problems}")


class TestGreedyNamedFixtures(unittest.TestCase):
    def test_greedy_recompute_fixture_is_legal_executable_and_near_optimal(self):
        sys = recompute_system()
        greedy = greedy_plan(sys, [0], slots=3)
        self.assertFalse(greedy.optimal)
        self.assertEqual(legal_trace_invariants(greedy, sys), [])
        result = SolverExecutor(sys).run(greedy, [0])
        self.assertEqual(result.outputs[Component(0, 0, 0)], Fraction(1))
        self.assertEqual(result.outputs[Component(0, 0, 1)], Fraction(-1, 360))
        # The greedy policy happens to reach the exact optimum on this fixture.
        self.assertGreaterEqual(greedy.solve_count, 6)

    def test_greedy_diamond_k4_legal_and_correct(self):
        sys = diamond_system()
        greedy = greedy_plan(sys, [0], slots=4)
        self.assertEqual(legal_trace_invariants(greedy, sys), [])
        result = SolverExecutor(sys).run(greedy, [0])
        # Hand computation: x4=5, x3=4, x2=1/4, x1=0, x0=27/8.
        self.assertEqual(result.outputs[Component(0, 0, 0)], Fraction(27, 8))

    def test_greedy_diamond_k3_reports_capacity_failure(self):
        sys = diamond_system()
        with self.assertRaises(SlotCapacityError):
            greedy_plan(sys, [0], slots=3)


class TestEmptyRequests(unittest.TestCase):
    def test_empty_requests_yields_empty_plan(self):
        sys = chain_system()
        plan = plan_recomputation(sys, [], slots=2)
        self.assertEqual(plan.actions, ())
        self.assertEqual(plan.steps, ())
        self.assertEqual(plan.solve_count, 0)
        self.assertTrue(plan.optimal)


if __name__ == "__main__":
    unittest.main()
