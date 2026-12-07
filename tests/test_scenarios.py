"""End-to-end synthetic scenarios for the situations called out in the task:

* K=1 with independent diagonal blocks (the tightest possible slot boundary);
* components output item by item that are later recomputed as dependencies;
* zero-coefficient blocks that must not create dependencies;
* block size > 1 and several RHS columns under tight slots, checked against
  an independent dense exact solve;
* full-system requests under the recomputation plan.
"""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from blocksolve import BlockSystem, Component, SolverExecutor, plan_recomputation
from fixtures import (
    independent_diagonal_system,
    recompute_system,
    random_scalar_system,
)
from oracle import dense_reference_solve


class TestK1IndependentBlocks(unittest.TestCase):
    def test_one_slot_sweeps_independent_diagonal_blocks(self):
        sys = independent_diagonal_system(n=4, q=2, seed=11)
        plan = plan_recomputation(sys, list(range(4)), slots=1)
        self.assertEqual(plan.min_solves, 4)
        self.assertEqual(plan.solve_count, 4)
        self.assertEqual([s.executed for s in plan.steps], [0, 1, 2, 3])
        # Each new solve evicts the previous block; the final block is retained.
        self.assertEqual([s.released for s in plan.steps], [(), (0,), (1,), (2,)])
        self.assertEqual(
            [s.retained for s in plan.steps],
            [(0,), (1,), (2,), (3,)],
        )
        result = SolverExecutor(sys).run(plan, list(range(4)))
        expected = dense_reference_solve(sys)
        self.assertEqual(set(result.outputs), {Component(*k) for k in expected})
        for key, value in expected.items():
            self.assertEqual(result.outputs[Component(*key)], value)


class TestOutputThenRecomputeInterleaving(unittest.TestCase):
    def test_requested_block_output_early_recomputed_later(self):
        sys = recompute_system()
        requests = [0, 3]  # block 3 is both requested and a dependency of 0
        plan = plan_recomputation(sys, requests, slots=3)
        self.assertEqual(plan.solve_count, 6)

        result = SolverExecutor(sys).run(plan, requests)
        expected = dense_reference_solve(sys)
        # Every requested component matches the independent dense solve.
        for comp in result.outputs:
            self.assertEqual(result.outputs[comp], expected[(comp.block, comp.row, comp.column)])

        # Chronology asserted from the trace: block 3's first solve is step 1
        # (delivery), its recompute is step 5, and block 0 completes at step 6.
        self.assertEqual(plan.steps[0].executed, 3)
        self.assertEqual(plan.steps[0].delivered_blocks, (3,))
        self.assertEqual(plan.steps[4].executed, 3)
        self.assertEqual(plan.steps[5].executed, 0)
        self.assertEqual(plan.steps[5].delivered_blocks, (0,))

        # The executor recorded two equal exact matrices for block 3.
        values3 = [ex.value for ex in result.step_executions if ex.trace.executed == 3]
        self.assertEqual(len(values3), 2)
        self.assertEqual(values3[0], values3[1])

    def test_full_system_under_three_slots(self):
        sys = recompute_system()
        executor = SolverExecutor(sys)
        solution = executor.solve(requests=None, slots=3)
        expected = dense_reference_solve(sys)
        self.assertEqual(set(solution.components), {Component(*k) for k in expected})
        for key, value in expected.items():
            self.assertEqual(solution.components[Component(*key)], value)


class TestZeroCoefficientNoDependency(unittest.TestCase):
    def test_zero_offdiag_listed_in_sparsity_is_ignored(self):
        # Same skeleton as the chain, but A[0][2] is an explicit zero block
        # and the sparsity listing nevertheless names edge 0 -> 2.
        blocks = [
            [[[2]], [[1]], [[0]]],
            [None, [[3]], [[1]]],
            [None, None, [[4]]],
        ]
        sys = BlockSystem(
            blocks,
            [[[1, 0]], [[2, 1]], [[3, 2]]],
            dependencies=[[1, 2], [2], []],
        )
        self.assertEqual(sys.deps, ((1,), (2,), ()))
        self.assertEqual(sys.minimum_slots_needed([0]), 2)

        plan = plan_recomputation(sys, [0], slots=2)
        self.assertEqual(plan.solve_count, 3)  # no recomputation needed
        self.assertEqual(plan.steps[-1].dependencies, (1,))
        result = SolverExecutor(sys).run(plan, [0])
        expected = dense_reference_solve(sys)
        self.assertEqual(
            result.outputs[Component(0, 0, 0)], expected[(0, 0, 0)]
        )
        # x2 = 3/4; x1 = (2 - 3/4)/3 = 5/12; x0 = (1 - 5/12)/2 = 7/24.
        self.assertEqual(result.outputs[Component(0, 0, 0)], Fraction(7, 24))

    def test_zero_coefficient_does_not_inflate_slot_requirement(self):
        # If A[0][2] were nonzero, block 0 would need {1,2} simultaneously
        # and K=2 would be impossible; the zero block keeps K=2 feasible.
        zero_sys = BlockSystem(
            [[[[2]], [[1]], [[0]]], [None, [[3]], [[1]]], [None, None, [[4]]]],
            [[[1]], [[2]], [[3]]],
        )
        nonzero_sys = BlockSystem(
            [[[[2]], [[1]], [[1]]], [None, [[3]], [[1]]], [None, None, [[4]]]],
            [[[1]], [[2]], [[3]]],
        )
        self.assertEqual(zero_sys.minimum_slots_needed([0]), 2)
        self.assertEqual(nonzero_sys.minimum_slots_needed([0]), 3)
        plan = plan_recomputation(zero_sys, [0], slots=2)
        self.assertEqual(plan.solve_count, 3)
        with self.assertRaises(Exception):
            plan_recomputation(nonzero_sys, [0], slots=2)


class TestRandomBlockSizeAndColumns(unittest.TestCase):
    def test_tight_slot_plans_match_dense_reference(self):
        import random

        rng = random.Random(99)
        for trial in range(12):
            n = rng.randint(3, 4)
            d = rng.choice([1, 2])
            q = rng.randint(1, 2)
            blocks = [[None] * n for _ in range(n)]
            for i in range(n):
                diag = [[0] * d for _ in range(d)]
                for r in range(d):
                    diag[r][r] = 10
                    for c in range(d):
                        if c != r and rng.random() < 0.6:
                            diag[r][c] = rng.randint(-2, 2)
                blocks[i][i] = diag
            for i in range(n):
                for j in range(i + 1, n):
                    if rng.random() < 0.55:
                        blocks[i][j] = [[rng.randint(-3, 3) for _ in range(d)] for _ in range(d)]
            rhs = [[[rng.randint(-6, 6) for _ in range(q)] for _ in range(d)] for _ in range(n)]
            sys = BlockSystem(blocks, rhs)

            closure = sys.closure(list(range(n)))
            need = max(len(sys.deps[i]) for i in closure) + 1
            k = min(need + 1, n + 1)
            plan = plan_recomputation(sys, list(range(n)), slots=k, max_states=500_000)
            result = SolverExecutor(sys).run(plan, list(range(n)))
            expected = dense_reference_solve(sys)
            self.assertEqual(len(result.outputs), n * d * q)
            for key, value in expected.items():
                self.assertEqual(
                    result.outputs[Component(*key)], value,
                    msg=f"trial {trial} key {key} plan {plan.solve_count} solves K={k}",
                )

    def test_seeded_scalar_plans_execute_with_cross_check(self):
        for seed in range(30):
            sys, req, _edges = random_scalar_system(seed + 5000, n=5)
            closure = sys.closure(req)
            need = max((len(sys.deps[i]) for i in closure), default=0) + 1
            k = need + 1
            plan = plan_recomputation(sys, req, slots=k)
            result = SolverExecutor(sys).run(plan, req)  # built-in cross-check
            self.assertEqual(len(result.outputs), len(sys.parse_requests(req)))


if __name__ == "__main__":
    unittest.main()
