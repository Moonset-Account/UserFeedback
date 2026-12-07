"""Smoke tests for the documented public API surface."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import blocksolve
from blocksolve import (
    BlockSystem,
    Component,
    ExecutionResult,
    PlanAction,
    RecomputePlan,
    Solution,
    SolverExecutor,
    StepTrace,
    execute_plan,
    greedy_plan,
    plan_recomputation,
)


class TestPublicApi(unittest.TestCase):
    def test_public_names_exported(self):
        for name in [
            "BlockSystem",
            "Component",
            "Solution",
            "SolverExecutor",
            "ExecutionResult",
            "RecomputePlan",
            "StepTrace",
            "PlanAction",
            "plan_recomputation",
            "greedy_plan",
            "execute_plan",
        ]:
            self.assertTrue(hasattr(blocksolve, name), name)
            self.assertIn(name, blocksolve.__all__)

    def test_version_string(self):
        self.assertIsInstance(blocksolve.__version__, str)
        self.assertTrue(blocksolve.__version__.count(".") >= 2)

    def test_end_to_end_imports_and_basic_flow(self):
        blocks = [
            [[[2]], [[1]]],
            [None, [[4]]],
        ]
        system = BlockSystem(blocks, [[[1]], [[3]]])
        executor = SolverExecutor(system)
        plan = executor.plan([0], slots=2)
        result = executor.run(plan, [0])
        self.assertIsInstance(plan, RecomputePlan)
        self.assertIsInstance(result, ExecutionResult)
        solution = executor.solve([0])
        self.assertIsInstance(solution, Solution)
        self.assertEqual(solution.get(0), result.outputs[Component(0, 0, 0)])


if __name__ == "__main__":
    unittest.main()
