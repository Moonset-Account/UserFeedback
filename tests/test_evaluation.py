"""求值与成本分布测试。

覆盖：AND/OR 短路、NOT 语义、p=0/1 边界、共享子式复用免费、
多节点交错求值、概率和为 1、确定性、输入校验。所有期望分布均由
人工枚举执行计划后以 Fraction 精确给出。
"""

import unittest
from fractions import Fraction

from boolean_acceptance import AND, NOT, OR, Leaf, collect_variables, cost_distribution, evaluate


class ShortCircuitDistributionTest(unittest.TestCase):
    def test_and_short_circuit_with_fractional_probability(self):
        # AND(x, y)，x=False, y=True；成本 x=3, y=5；先左概率 1/3。
        # 先左 -> 短路，只付 3；先右 -> 先付 5 再付 3，共 8。
        x, y = Leaf("x", 3), Leaf("y", 5)
        result = evaluate(AND(x, y, Fraction(1, 3)), {"x": False, "y": True})
        self.assertFalse(result.result)
        self.assertEqual(result.distribution, {3: Fraction(1, 3), 8: Fraction(2, 3)})
        self.assertEqual(result.support, (3, 8))
        self.assertEqual(result.expected_cost, Fraction(19, 3))

    def test_or_short_circuit_with_fractional_probability(self):
        # OR(x, y)，x=True, y=False；先左 -> 只付 3，先右 -> 付 8。
        x, y = Leaf("x", 3), Leaf("y", 5)
        result = evaluate(OR(x, y, Fraction(1, 3)), {"x": True, "y": False})
        self.assertTrue(result.result)
        self.assertEqual(result.distribution, {3: Fraction(1, 3), 8: Fraction(2, 3)})

    def test_no_short_circuit_charges_both_leaves_regardless_of_order(self):
        x, y = Leaf("x", 3), Leaf("y", 5)
        result = evaluate(AND(x, y, Fraction(1, 3)), {"x": True, "y": True})
        self.assertTrue(result.result)
        self.assertEqual(result.distribution, {8: Fraction(1)})

    def test_boundary_probability_left_never_first(self):
        # p=0：必然先算右子式。AND 下 y=True 不短路，随后再算 x=False。
        x, y = Leaf("x", 3), Leaf("y", 5)
        result = evaluate(AND(x, y, 0), {"x": False, "y": True})
        self.assertFalse(result.result)
        self.assertEqual(result.distribution, {8: Fraction(1)})

    def test_boundary_probability_always_left_first(self):
        x, y = Leaf("x", 3), Leaf("y", 5)
        result = evaluate(OR(x, y, 1), {"x": True, "y": False})
        self.assertTrue(result.result)
        self.assertEqual(result.distribution, {3: Fraction(1)})

    def test_not_node_semantics_and_costs(self):
        x, y = Leaf("x", 2), Leaf("y", 7)
        # NOT(AND(x, y))，x=False, y=True：NOT 自身无成本、不随机；
        # 内层 AND 先左（1/2）则短路只付 2，先右（1/2）则两侧都算付 9。
        result = evaluate(NOT(AND(x, y)), {"x": False, "y": True})
        self.assertTrue(result.result)
        self.assertEqual(result.distribution, {2: Fraction(1, 2), 9: Fraction(1, 2)})

    def test_nested_not_preserves_value(self):
        x = Leaf("x", 4)
        result = evaluate(NOT(NOT(x)), {"x": False})
        self.assertFalse(result.result)
        self.assertEqual(result.distribution, {4: Fraction(1)})

    def test_chain_without_any_gate_is_degenerate_distribution(self):
        # 没有 AND/OR 节点时只有一种执行计划，分布退化为单点。
        x = Leaf("x", 4)
        result = evaluate(NOT(NOT(NOT(x))), {"x": True})
        self.assertFalse(result.result)
        self.assertEqual(result.distribution, {4: Fraction(1)})
        self.assertEqual(result.expected_cost, 4)


class SharedSubexpressionTest(unittest.TestCase):
    def test_shared_leaf_charged_once_even_when_both_sides_evaluated(self):
        # AND(x, OR(x, y))，全 True：x 是同一个共享节点。
        x, y = Leaf("x", 3), Leaf("y", 5)
        root = AND(x, OR(x, y))
        result = evaluate(root, {"x": True, "y": True})
        self.assertTrue(result.result)
        # 外 AND 先左：先付 3，内 OR 先左复付 0、先右再付 5 -> {3:1/2, 8:1/2}
        # 外 AND 先右：内 OR 先左付 3、先右付 8，外层复用 x -> 同样 {3,8}
        self.assertEqual(result.distribution, {3: Fraction(1, 2), 8: Fraction(1, 2)})

    def test_shared_leaf_short_circuit_can_skip_paid_evaluation(self):
        # AND(x, OR(x, y))，x=False, y=True：
        # 外 AND 先左 -> 短路，只付 3（概率 1/2）
        # 外 AND 先右 -> 内 OR：x=False 不短路，再算 y=True，付 8（概率 1/2）
        x, y = Leaf("x", 3), Leaf("y", 5)
        root = AND(x, OR(x, y))
        result = evaluate(root, {"x": False, "y": True})
        self.assertFalse(result.result)
        self.assertEqual(result.distribution, {3: Fraction(1, 2), 8: Fraction(1, 2)})

    def test_interleaved_shared_gate_distribution(self):
        # g = AND(x, y)，root = OR(g, g)，x=y=True。外层 OR 永不短路，
        # 但 g 是同一共享节点：先被求值的一侧完整计算 g，另一侧复用免费。
        # 四个等概率计划（外层顺序 x 内层顺序），成本只来自不同叶节点：
        # 内层先 x -> 先付 4 再付 6（成本 10 固定），先 y 同理也是 10，
        # 因此共享使总成本恒为 10，绝不会因重复求值变成 20。
        x, y = Leaf("x", 4), Leaf("y", 6)
        g = AND(x, y)
        root = OR(g, g)
        result = evaluate(root, {"x": True, "y": True})
        self.assertTrue(result.result)
        self.assertEqual(result.distribution, {10: Fraction(1)})

    def test_interleaved_shared_gate_visible_inner_order_via_second_leaf(self):
        # 互补场景：g = OR(x, y)，root = AND(g, g)，x=False, y=True。
        # 内层 OR 先 x（1/2）-> 不短路再算 y，付 4+6=10；
        # 内层 OR 先 y（1/2）-> 短路，只付 6。共享侧复用免费。
        x, y = Leaf("x", 4), Leaf("y", 6)
        g = OR(x, y)
        root = AND(g, g)
        result = evaluate(root, {"x": False, "y": True})
        self.assertTrue(result.result)
        self.assertEqual(result.distribution, {6: Fraction(1, 2), 10: Fraction(1, 2)})

    def test_distinct_leaf_nodes_sharing_variable_name_are_billed_separately(self):
        # 两个不同节点绑定同一变量名：共享按节点身份而非变量名计费。
        a, b = Leaf("s", 4), Leaf("s", 4)
        root = AND(a, b)
        result = evaluate(root, {"s": True})
        self.assertTrue(result.result)
        self.assertEqual(result.distribution, {8: Fraction(1)})

    def test_zero_cost_leaves(self):
        x, y = Leaf("x", 0), Leaf("y", 0)
        result = evaluate(OR(x, y), {"x": False, "y": True})
        self.assertTrue(result.result)
        self.assertEqual(result.distribution, {0: Fraction(1)})


class DistributionInvariantsTest(unittest.TestCase):
    def test_probabilities_sum_to_one_and_costs_non_negative(self):
        x, y, z = Leaf("x", 2), Leaf("y", 3), Leaf("z", 5)
        root = AND(OR(x, y, Fraction(2, 5)), NOT(AND(y, z, Fraction(3, 7))))
        for assignment in (
            {"x": False, "y": True, "z": False},
            {"x": True, "y": False, "z": True},
            {"x": False, "y": False, "z": False},
        ):
            with self.subTest(assignment=assignment):
                result = evaluate(root, assignment)
                self.assertEqual(sum(result.distribution.values()), Fraction(1))
                self.assertTrue(all(cost >= 0 for cost in result.support))
                self.assertEqual(set(result.distribution), set(result.support))

    def test_evaluation_is_deterministic(self):
        x, y = Leaf("x", 1), Leaf("y", 2)
        root = AND(x, OR(y, x, Fraction(1, 4)), Fraction(3, 4))
        assignment = {"x": True, "y": False}
        first = evaluate(root, assignment).distribution
        second = evaluate(root, assignment).distribution
        self.assertEqual(first, second)

    def test_cost_distribution_helper_matches_evaluate(self):
        x = Leaf("x", 1)
        self.assertEqual(cost_distribution(x, {"x": True}), {1: Fraction(1)})

    def test_missing_and_typed_variables_are_rejected(self):
        x, y = Leaf("x", 1), Leaf("y", 2)
        root = AND(x, y)
        with self.assertRaises(ValueError):
            evaluate(root, {"x": True})
        with self.assertRaises(TypeError):
            evaluate(root, {"x": True, "y": 1})
        with self.assertRaises(TypeError):
            evaluate(root, True)  # type: ignore[arg-type]

    def test_extra_assignment_variables_allowed_at_evaluation_layer(self):
        x = Leaf("x", 1)
        result = evaluate(x, {"x": True, "unused": False})
        self.assertTrue(result.result)

    def test_collect_variables_reflects_dag(self):
        x, y = Leaf("x", 1), Leaf("y", 2)
        self.assertEqual(collect_variables(OR(x, AND(y, x))), frozenset({"x", "y"}))


if __name__ == "__main__":
    unittest.main()
