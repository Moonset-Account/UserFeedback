"""Tests for the classic matrix-chain MAC DP and tree enumeration."""

from __future__ import annotations

import unittest

from matrix_chain_planner import (
    KernelSpec,
    Layout,
    MatrixInput,
    PlanRequest,
    build_mac_optimal_trees,
    iter_split_trees,
    mac_min_cost,
    render_parenthesization,
    tree_macs,
)
from matrix_chain_planner.chain import SplitLeaf, SplitNode


class MacDpTests(unittest.TestCase):
    def test_textbook_three_matrix_optimum(self) -> None:
        # Classic [10, 30, 5, 60] example: ((A0*A1)*A2) costs 4500,
        # while (A0*(A1*A2)) costs 27000.
        dims = [10, 30, 5, 60]
        self.assertEqual(mac_min_cost(dims), 4500)
        trees = build_mac_optimal_trees(dims)
        self.assertEqual(len(trees), 1)
        self.assertEqual(render_parenthesization(trees[0]), "((A0*A1)*A2)")
        self.assertEqual(tree_macs(dims, trees[0]), 4500)

    def test_trap_dims_have_two_deep_optima(self) -> None:
        dims = [2, 3, 5, 3, 2]
        self.assertEqual(mac_min_cost(dims), 72)
        trees = build_mac_optimal_trees(dims)
        rendered = {render_parenthesization(t, ["A0", "A1", "A2", "A3"]) for t in trees}
        self.assertEqual(
            rendered,
            {
                "(A0*(A1*(A2*A3)))",
                "(((A0*A1)*A2)*A3)",
            },
        )
        for t in trees:
            self.assertEqual(tree_macs(dims, t), 72)

    def test_catalan_tree_counts(self) -> None:
        self.assertEqual(len(list(iter_split_trees(2))), 1)
        self.assertEqual(len(list(iter_split_trees(3))), 2)
        self.assertEqual(len(list(iter_split_trees(4))), 5)
        self.assertEqual(len(list(iter_split_trees(5))), 14)

    def test_render_with_labels(self) -> None:
        tree = SplitNode(
            l=0, r=2, split=1,
            left=SplitLeaf(index=0),
            right=SplitLeaf(index=1),
        )
        self.assertEqual(render_parenthesization(tree, ["X", "Y"]), "(X*Y)")
        self.assertEqual(render_parenthesization(tree), "(A0*A1)")


class InputValidationTests(unittest.TestCase):
    def _matrices(self, pairs):
        return [
            MatrixInput(i, r, c, f"B{i}")
            for i, (r, c) in enumerate(pairs)
        ]

    def test_incompatible_adjacent_shapes_raise(self) -> None:
        from matrix_chain_planner import KernelSpec, PlanRequest

        mats = self._matrices([(2, 3), (4, 5)])  # 3 != 4
        kernel = KernelSpec("k", frozenset({(Layout.ROW_MAJOR,) * 3}))
        with self.assertRaises(ValueError):
            PlanRequest(tuple(mats), kernels=(kernel,))

    def test_empty_allowed_layouts_raise(self) -> None:
        with self.assertRaises(ValueError):
            MatrixInput(0, 2, 2, "B0", allowed_layouts=frozenset())

    def test_non_positive_shape_raises(self) -> None:
        with self.assertRaises(ValueError):
            MatrixInput(0, 0, 2, "B0")

    def test_layout_parsing(self) -> None:
        self.assertIs(Layout.parse("C"), Layout.ROW_MAJOR)
        self.assertIs(Layout.parse("row-major"), Layout.ROW_MAJOR)
        self.assertIs(Layout.parse("F"), Layout.COL_MAJOR)
        self.assertIs(Layout.parse("column"), Layout.COL_MAJOR)
        self.assertEqual(Layout.ROW_MAJOR.other, Layout.COL_MAJOR)
        with self.assertRaises(ValueError):
            Layout.parse("nonsense")

    def test_cap_and_kernel_validation(self) -> None:
        mats = self._matrices([(2, 2), (2, 2)])
        good_kernel = KernelSpec("k", frozenset({(Layout.ROW_MAJOR,) * 3}))
        with self.assertRaises(ValueError):
            PlanRequest(tuple(mats), kernels=())
        with self.assertRaises(ValueError):
            PlanRequest(tuple(mats), kernels=(good_kernel,), memory_cap=-1)
        with self.assertRaises(ValueError):
            KernelSpec("k-bad", frozenset({(Layout.ROW_MAJOR,) * 3}), workspace=-1)
        with self.assertRaises(ValueError):
            KernelSpec("k-empty", frozenset())
        # A valid request with an explicit buffer-size override is accepted.
        request = PlanRequest(
            tuple(mats), kernels=(good_kernel,), buffer_sizes={"B0": 8, "B1": 8}
        )
        self.assertEqual(request.buffer_size("B0"), 8)

    def test_minimum_chain_and_buffer_size_conflict(self) -> None:
        kernel = KernelSpec("k", frozenset({(Layout.ROW_MAJOR,) * 3}))
        single = (MatrixInput(0, 2, 2, "B0"),)
        with self.assertRaises(ValueError):
            PlanRequest(single, kernels=(kernel,))
        mats = self._matrices([(2, 2), (2, 2)])
        with self.assertRaises(ValueError):
            PlanRequest(
                tuple(mats), kernels=(kernel,), buffer_sizes={"B0": 1}
            )
        reserved = (
            MatrixInput(0, 2, 2, "out:0:2"),
            MatrixInput(1, 2, 2, "B1"),
        )
        with self.assertRaises(ValueError):
            PlanRequest(reserved, kernels=(kernel,))

    def test_duplicate_kernel_id_and_index_mismatch(self) -> None:
        triple = frozenset({(Layout.ROW_MAJOR,) * 3})
        k1 = KernelSpec("dup", triple)
        k2 = KernelSpec("dup", triple)
        mats = self._matrices([(2, 2), (2, 2)])
        with self.assertRaises(ValueError):
            PlanRequest(tuple(mats), kernels=(k1, k2))
        bad_index = (
            MatrixInput(7, 2, 2, "B0"),
            MatrixInput(1, 2, 2, "B1"),
        )
        with self.assertRaises(ValueError):
            PlanRequest(bad_index, kernels=(KernelSpec("k", triple),))


if __name__ == "__main__":
    unittest.main()
