import unittest

from replay_export import ByteCostTable, compile_publication, optimize_expression
from replay_export.costs import DEFAULT_PRICES
from replay_export.scenarios import permission_branch_tree, twelve_version_chain


class OptimizerSearchTests(unittest.TestCase):
    def test_twelve_versions_is_exhaustively_searched(self):
        tree = twelve_version_chain()
        compiled = compile_publication(tree)
        result = optimize_expression(compiled)

        self.assertEqual(len(tree.nodes), 12)
        # 11 non-root nodes, each has delta/keyframe choices, times two id schemes.
        self.assertEqual(result.candidates_evaluated, 2**11 * 2)
        self.assertLessEqual(result.best_bytes, result.baseline_bytes)
        self.assertEqual(
            sum(result.plan.breakdown.values()), result.plan.total_bytes
        )

    def test_over_limit_is_rejected(self):
        tree = twelve_version_chain()
        compiled = compile_publication(tree)
        with self.assertRaises(ValueError):
            optimize_expression(compiled, max_versions=11)

    def test_expensive_keyframes_choose_merged_delta_chain(self):
        tree = twelve_version_chain()
        compiled = compile_publication(tree)
        costs = ByteCostTable(
            {
                **DEFAULT_PRICES,
                "keyframe_header": 10_000,
                "keyframe_layer": 10_000,
            }
        )
        result = optimize_expression(compiled, costs)

        self.assertTrue(all(mode == "delta" for mode in result.plan.modes.values()))
        self.assertEqual(len(result.plan.blocks), 1)
        self.assertEqual(
            result.plan.blocks[0].node_ids,
            tuple(f"v{i}" for i in range(1, 12)),
        )
        self.assertLess(result.best_bytes, result.baseline_bytes)

    def test_cheap_keyframes_can_be_global_minimum(self):
        tree = twelve_version_chain()
        compiled = compile_publication(tree)
        prices = {key: 0 for key in DEFAULT_PRICES}
        prices.update(
            {
                "operation_record": 100,
                "keyframe_header": 1,
                "keyframe_layer": 1,
            }
        )
        costs = ByteCostTable(prices)
        result = optimize_expression(compiled, costs)

        self.assertTrue(all(mode == "keyframe" for mode in result.plan.modes.values()))
        # Node v_k stores k active layers: sum_k (1 header + k layers) = 77.
        self.assertEqual(result.best_bytes, 11 + sum(range(1, 12)))
        self.assertEqual(result.best_bytes, 77)

    def test_cost_table_can_prefer_source_ids_over_compact_renumbering(self):
        tree, policy = permission_branch_tree()
        compiled = compile_publication(tree, policy)
        costs = ByteCostTable(
            {
                **DEFAULT_PRICES,
                "compact_id": 100,
                "source_id_byte": 0,
            }
        )
        result = optimize_expression(compiled, costs)
        self.assertFalse(result.plan.renumber)

    def test_invalid_cost_price_is_rejected(self):
        with self.assertRaises(ValueError):
            ByteCostTable({"absolute_cell": -1})


if __name__ == "__main__":
    unittest.main()
