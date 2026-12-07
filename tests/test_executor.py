"""Tests for the exact-arithmetic plan executor."""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from blocksolve import Component, SolverExecutor, execute_plan, plan_recomputation
from blocksolve.errors import PlanExecutionError
from blocksolve.planner import PlanAction, RecomputePlan
from fixtures import chain_system, recompute_system


class TestExecuteChain(unittest.TestCase):
    def test_k2_plan_outputs_match_direct_exact_solve(self):
        sys = chain_system()
        plan = plan_recomputation(sys, [0], 2)
        result = execute_plan(sys, plan, [0])
        self.assertEqual(result.outputs[Component(0, 0, 0)], Fraction(7, 24))
        # Six... three step executions, one per solve.
        self.assertEqual(len(result.step_executions), 3)
        # The executor's built-in cross-check already compares with direct solve.

    def test_facade_solve_with_and_without_slots(self):
        sys = recompute_system()
        executor = SolverExecutor(sys)
        direct = executor.solve([0, 3])
        bounded = executor.solve([0, 3], slots=3)
        self.assertEqual(bounded.components, direct.components)
        self.assertEqual(bounded.components[Component(0, 0, 0)], Fraction(1))
        self.assertEqual(bounded.components[Component(3, 0, 0)], Fraction(4))

    def test_plan_and_run_returns_trace_values(self):
        sys = recompute_system()
        plan, result = SolverExecutor(sys).plan_and_run([0], 3)
        self.assertEqual(plan.solve_count, 6)
        # Every recorded step carries a d x q rational matrix.
        for execution in result.step_executions:
            value = execution.value
            self.assertEqual(len(value), 1)  # scalar blocks
            self.assertEqual(len(value[0]), 2)  # two RHS columns
        # Recomputed block 3 appears in two step executions with equal values.
        block3_values = [
            ex.value[0][0]
            for ex in result.step_executions
            if ex.trace.executed == 3
        ]
        self.assertEqual(len(block3_values), 2)
        self.assertEqual(block3_values[0], block3_values[1])
        self.assertEqual(block3_values[0], Fraction(4))


class TestItemByItemOutput(unittest.TestCase):
    def test_requested_block_output_at_first_solve_even_if_recomputed(self):
        sys = recompute_system()
        plan = plan_recomputation(sys, [0, 3], 3)
        result = execute_plan(sys, plan, [0, 3])
        # Block 3 was produced at step 1 and again at step 5; the caller's
        # component is captured from the first production.
        first = result.step_executions[0]
        self.assertEqual(first.trace.executed, 3)
        self.assertIn(Component(3, 0, 0), first.outputs)
        self.assertEqual(first.outputs[Component(3, 0, 0)], Fraction(4))
        recompute = result.step_executions[4]  # fifth step (0-based index 4)
        self.assertEqual(recompute.trace.executed, 3)
        self.assertEqual(recompute.outputs, {})  # not re-delivered
        self.assertEqual(result.outputs[Component(0, 0, 0)], Fraction(1))
        # Second RHS column of block 0 is the fractional value -1/360.
        self.assertEqual(result.outputs[Component(0, 0, 1)], Fraction(-1, 360))


class TestExecutorDefensiveChecks(unittest.TestCase):
    def _bogus_plan(self, actions):
        return RecomputePlan(
            slots=2,
            requested_blocks=(0,),
            closure=(0, 1, 2),
            actions=tuple(actions),
            steps=(),
            solve_count=sum(1 for a in actions if a.kind == "solve"),
            release_count=sum(1 for a in actions if a.kind == "release"),
            optimal=False,
            method="test-bogus",
        )

    def test_solve_with_missing_dependency_raises(self):
        sys = chain_system()  # block 0 depends on 1, which depends on 2
        # Try to solve block 0 first with empty slots.
        plan = self._bogus_plan([PlanAction("solve", 0)])
        with self.assertRaises(PlanExecutionError):
            execute_plan(sys, plan, [0], cross_check=False)

    def test_release_absent_block_raises(self):
        sys = chain_system()
        plan = self._bogus_plan([PlanAction("release", 2)])
        with self.assertRaises(PlanExecutionError):
            execute_plan(sys, plan, [], cross_check=False)

    def test_solve_without_free_slot_raises(self):
        sys = chain_system()
        # A legal K=2 plan, but declare only 1 slot: the second solve finds
        # the single slot occupied by block 2 and must be rejected.
        plan = plan_recomputation(sys, [0], slots=2)
        plan.slots = 1  # RecomputePlan is a mutable dataclass; tamper with limit
        with self.assertRaises(PlanExecutionError) as ctx:
            execute_plan(sys, plan, [0], cross_check=False)
        self.assertIn("slot", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
