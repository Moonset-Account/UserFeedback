"""Tests for BlockSystem construction, dependency derivation and exact solve."""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from blocksolve import BlockSystem, Component
from blocksolve.errors import (
    ComponentRequestError,
    InvalidSystemError,
    SingularDiagonalError,
)
from oracle import dense_reference_solve


def chain_scalar_system():
    # 2 x0 +   x1        = 1
    #       3 x1 +  x2  = 2
    #             4 x2  = 3
    blocks = [
        [[[2]], [[1]], None],
        [None, [[3]], [[1]]],
        [None, None, [[4]]],
    ]
    rhs = [[[1]], [[2]], [[3]]]
    return BlockSystem(blocks, rhs)


class TestHandComputedBlockSolve(unittest.TestCase):
    def test_scalar_chain_exact_values(self):
        sys = chain_scalar_system()
        sol = sys.solve_all()
        self.assertEqual(sol.get(2), Fraction(3, 4))
        self.assertEqual(sol.get(1), Fraction(5, 12))
        self.assertEqual(sol.get(0), Fraction(7, 24))

    def test_two_rhs_columns(self):
        blocks = [
            [[[2]], [[1]]],
            [None, [[4]]],
        ]
        rhs = [
            [[1, 0]],   # b0 columns
            [[3, 8]],
        ]
        sys = BlockSystem(blocks, rhs)
        sol = sys.solve_all()
        # col0: x1 = 3/4; x0 = (1 - 3/4)/2 = 1/8
        # col1: x1 = 2;    x0 = (0 - 2)/2 = -1
        self.assertEqual(sol.get(0, 0, 0), Fraction(1, 8))
        self.assertEqual(sol.get(1, 0, 0), Fraction(3, 4))
        self.assertEqual(sol.get(0, 0, 1), Fraction(-1))
        self.assertEqual(sol.get(1, 0, 1), Fraction(2))

    def test_block_size_two_against_dense_oracle(self):
        blocks = [
            [
                [[2, 0], [0, 2]],
                [[1, 0], [0, 1]],
                None,
            ],
            [
                None,
                [[3, 0], [0, 3]],
                [[0, 1], [1, 0]],
            ],
            [
                None,
                None,
                [[1, 0], [0, 1]],
            ],
        ]
        rhs = [
            [[1, 0], [0, 1]],
            [[0, 1], [1, 0]],
            [[1, 1], [1, 1]],
        ]
        sys = BlockSystem(blocks, rhs)
        expected = dense_reference_solve(sys)
        sol = sys.solve_all()
        for key, value in expected.items():
            comp = Component(*key)
            self.assertEqual(sol.components[comp], value, f"mismatch at {key}")

    def test_random_block_system_matches_dense_reference(self):
        import random

        rng = random.Random(20261208)
        for trial in range(20):
            n = rng.randint(2, 5)
            d = rng.choice([1, 2, 3])
            q = rng.randint(1, 3)
            blocks = [[None] * n for _ in range(n)]
            for i in range(n):
                # Strictly diagonally dominant -> guaranteed invertible over Q.
                diag = [[0] * d for _ in range(d)]
                for r in range(d):
                    diag[r][r] = 10
                    for c in range(d):
                        if c != r and rng.random() < 0.6:
                            diag[r][c] = rng.randint(-2, 2)
                blocks[i][i] = diag
            for i in range(n):
                for j in range(i + 1, n):
                    if rng.random() < 0.5:
                        cell = [[rng.randint(-3, 3) for _ in range(d)] for _ in range(d)]
                        if all(v == 0 for row in cell for v in row):
                            cell[0][0] = 1
                        blocks[i][j] = cell
            rhs = [
                [[rng.randint(-5, 5) for _ in range(q)] for _ in range(d)]
                for _ in range(n)
            ]
            sys = BlockSystem(blocks, rhs)
            expected = dense_reference_solve(sys)
            sol = sys.solve_all()
            expected_keys = {Component(*key) for key in expected}
            self.assertEqual(set(sol.components), expected_keys)
            for key, value in expected.items():
                self.assertEqual(
                    sol.components[Component(*key)],
                    value,
                    msg=f"trial {trial} mismatch at {key}",
                )


class TestDependencyDerivation(unittest.TestCase):
    def test_nonzero_blocks_are_edges(self):
        sys = chain_scalar_system()
        self.assertEqual(sys.deps, ((1,), (2,), ()))

    def test_zero_coefficient_block_creates_no_dependency(self):
        # Block 0 lists block 2 in the sparse structure, but A[0][2] is the
        # all-zero block: the term vanishes and no dependency is created.
        blocks = [
            [[[2]], [[1]], [[0]]],
            [None, [[3]], [[1]]],
            [None, None, [[4]]],
        ]
        sys = BlockSystem(blocks, [[[1]], [[2]], [[3]]], dependencies=[[1, 2], [2], []])
        self.assertEqual(sys.deps[0], (1,))
        self.assertEqual(sys.deps[1], (2,))
        self.assertEqual(sys.deps[2], ())

    def test_none_block_and_all_zero_equivalent(self):
        blocks_none = [
            [[[2]], None],
            [None, [[4]]],
        ]
        blocks_zero = [
            [[[2]], [[0]]],
            [None, [[4]]],
        ]
        s1 = BlockSystem(blocks_none, [[[1]], [[2]]])
        s2 = BlockSystem(blocks_zero, [[[1]], [[2]]])
        self.assertEqual(s1.deps, ((), ()))
        self.assertEqual(s2.deps, ((), ()))
        self.assertEqual(
            s1.solve_requested([0]).components[Component(0, 0, 0)],
            s2.solve_requested([0]).components[Component(0, 0, 0)],
        )
        self.assertEqual(s1.solve_requested([0]).get(0), s2.solve_requested([0]).get(0))

    def test_explicit_sparsity_intersects_coefficients(self):
        # Coefficient A[0][1] is nonzero but sparsity omits it -> no edge.
        blocks = [
            [[[2]], [[5]], None],
            [None, [[3]], None],
            [None, None, [[4]]],
        ]
        sys = BlockSystem(blocks, [[[1]], [[2]], [[3]]], dependencies=[[], [], []])
        self.assertEqual(sys.deps[0], ())
        # Block 0 then solves from its diagonal alone.
        sol = sys.solve_requested([0])
        self.assertEqual(sol.get(0), Fraction(1, 2))

    def test_closure_follows_edges(self):
        sys = chain_scalar_system()
        self.assertEqual(sys.closure([0]), (0, 1, 2))
        self.assertEqual(sys.closure([2]), (2,))
        self.assertEqual(sys.closure([1]), (1, 2))


class TestValidation(unittest.TestCase):
    def test_below_diagonal_nonzero_rejected(self):
        blocks = [
            [[[2]], None],
            [[[1]], [[3]]],  # A[1][0] below diagonal is nonzero
        ]
        with self.assertRaises(InvalidSystemError):
            BlockSystem(blocks, [[[1]], [[2]]])

    def test_singular_diagonal_rejected(self):
        blocks = [[[[1, 1], [2, 2]]]]  # singular 2x2 diagonal, n=1
        with self.assertRaises(SingularDiagonalError):
            BlockSystem(blocks, [[[1], [2]]])

    def test_ragged_block_rejected(self):
        blocks = [[[[1, 2], [3]]]]
        with self.assertRaises(InvalidSystemError):
            BlockSystem(blocks, [[[1], [2]]])

    def test_rhs_count_mismatch_rejected(self):
        with self.assertRaises(InvalidSystemError):
            BlockSystem([[[[2]]]], [[[1]], [[2]]])

    def test_bad_request_block(self):
        sys = chain_scalar_system()
        with self.assertRaises(ComponentRequestError):
            sys.parse_requests([5])
        with self.assertRaises(ComponentRequestError):
            sys.parse_requests([(0, 1, 0)])  # block size is 1 -> row 1 invalid
        with self.assertRaises(ComponentRequestError):
            sys.parse_requests([(0, 0, 2)])  # only one rhs column


class TestRequestsAndIO(unittest.TestCase):
    def test_request_forms(self):
        sys = BlockSystem(
            [[[[2, 0], [0, 2]]]],
            [[[1, 2], [3, 4]]],
        )
        self.assertEqual(len(sys.parse_requests(None)), 4)  # 1 block * 2 rows * 2 cols
        self.assertEqual(len(sys.parse_requests([0])), 4)
        comps = sys.parse_requests([(0, 1, 1)])
        self.assertEqual(comps, (Component(0, 1, 1),))
        comps2 = sys.parse_requests([Component(0, 0, 0), (0, 1, 1)])
        self.assertEqual(len(comps2), 2)

    def test_requested_subset_only_solves_closure(self):
        sys = chain_scalar_system()
        sol = sys.solve_requested([2])
        self.assertEqual(set(sol.block_values), {2})
        self.assertEqual(sol.get(2), Fraction(3, 4))

    def test_flat_columns_constructor(self):
        blocks = chain_scalar_system().blocks
        # q=1 flat column length n*d = 3, block-major scalar.
        sys = BlockSystem.from_columns(blocks, [[1, 2, 3]])
        self.assertEqual(sys.rhs_columns, 1)
        self.assertEqual(sys.solve_all().get(0), Fraction(7, 24))

    def test_dict_roundtrip(self):
        sys = chain_scalar_system()
        data = sys.to_dict()
        restored = BlockSystem.from_dict(data)
        self.assertEqual(restored.deps, sys.deps)
        self.assertEqual(restored.solve_all().components, sys.solve_all().components)

    def test_from_dict_rhs_columns(self):
        data = {
            "blocks": [[[[2]], [[1]]], [None, [[4]]]],
            "rhs_columns": [[1, 3]],
            "requests": [0],
        }
        sys = BlockSystem.from_dict(data)
        sol = sys.solve_requested([0])
        # x1 = 3/4; x0 = (1 - 3/4)/2 = 1/8
        self.assertEqual(sol.get(0), Fraction(1, 8))

    def test_to_dict_is_json_safe(self):
        import json

        sys = chain_scalar_system()
        text = json.dumps(sys.to_dict())
        again = BlockSystem.from_dict(json.loads(text))
        self.assertEqual(again.solve_all().components, sys.solve_all().components)


if __name__ == "__main__":
    unittest.main()
