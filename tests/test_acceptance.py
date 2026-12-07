"""发布前验收测试：同公开结果下的成本分布对比与额外披露证据。

场景全部由合成布尔变量构成：
* 规则真假允许公开，因此不同公开结果的组之间从不比较；
* 只有同一公开结果、同一公开输入下不同秘密赋值出现不同成本分布，
  才判定为额外披露，并要求给出确切 Fraction 概率差。
"""

import unittest
from fractions import Fraction

from boolean_acceptance import (
    AND,
    OR,
    AcceptanceReport,
    Leaf,
    accept,
    secret_assignments_for,
)


class LeakageDetectionTest(unittest.TestCase):
    def build_leaky_tree(self):
        # p 为公开变量；两个不同的私密叶节点绑定同一秘密变量 s。
        pub = Leaf("p", 1)
        s1 = Leaf("s", 4)
        s2 = Leaf("s", 4)
        return OR(pub, AND(s1, s2))

    def test_leak_reported_with_exact_fractional_witness(self):
        tree = self.build_leaky_tree()
        report = accept(tree, {"p": True}, secret_assignments_for(tree, ["s"]))
        self.assertIsInstance(report, AcceptanceReport)
        self.assertTrue(report.leaks)
        self.assertFalse(report.accepted)
        self.assertEqual(report.covered_public_results, frozenset({True}))

        witness = report.witness
        self.assertIsNotNone(witness)
        self.assertTrue(witness.public_result)
        self.assertEqual(witness.assignment_a, {"s": False})
        self.assertEqual(witness.assignment_b, {"s": True})
        # s=False：AND 短路，内层只触达一个 s 叶 -> 成本 5，概率 1/2；
        # s=True：两个 s 叶都触达 -> 成本 9，成本 5 的概率为 0。
        self.assertEqual(witness.cost, 5)
        self.assertEqual(witness.probability_a, Fraction(1, 2))
        self.assertEqual(witness.probability_b, Fraction(0))
        self.assertEqual(
            witness.probability_difference,
            witness.probability_a - witness.probability_b,
        )
        self.assertEqual(witness.probability_difference, Fraction(1, 2))

    def test_distributions_stored_per_candidate_assignment(self):
        tree = self.build_leaky_tree()
        report = accept(tree, {"p": True}, secret_assignments_for(tree, ["s"]))
        self.assertEqual(set(report.evaluations), {"assignment_0", "assignment_1"})
        for evaluation in report.evaluations.values():
            self.assertEqual(sum(evaluation.distribution.values()), Fraction(1))

    def test_no_leak_when_secret_cannot_change_observable_costs(self):
        # 公开 p=True，且 OR 固定先算左子式（p=1），必然短路，
        # 私密 s 所在右子树永远不被触达：两种秘密赋值分布完全相同。
        pub = Leaf("p", 2)
        secret = Leaf("s", 9)
        tree = OR(pub, secret, 1)
        report = accept(tree, {"p": True}, secret_assignments_for(tree, ["s"]))
        self.assertFalse(report.leaks)
        self.assertEqual(report.covered_public_results, frozenset({True}))
        for evaluation in report.evaluations.values():
            self.assertEqual(evaluation.distribution, {2: Fraction(1)})

    def test_groups_are_compared_only_within_same_public_result(self):
        # 对称结构 + 对称成本：同一公开结果内的不同秘密赋值分布一致；
        # True 组与 False 组之间允许存在差异（结果真假本身公开）。
        a, b = Leaf("a", 3), Leaf("b", 3)
        tree = AND(a, OR(a, b))
        secrets = secret_assignments_for(tree, ["a", "b"])
        report = accept(tree, {}, secrets)
        self.assertFalse(report.leaks)
        self.assertEqual(report.covered_public_results, frozenset({False, True}))
        # AND 为 True 要求 a=True（此时内 OR 也为 True），共 2 种赋值；
        # a=False 的 2 种赋值归入 False 组，共享叶 a 使两组内部分布一致。
        self.assertEqual(len(report.groups[True]), 2)
        self.assertEqual(len(report.groups[False]), 2)
        for evaluation in report.evaluations.values():
            # 四个赋值的成本分布两两在同组内一致，因此组内比较无泄露；
            # 具体分布随短路/顺序变化，但同组候选之间不可区分。
            self.assertEqual(
                evaluation.distribution,
                {3: Fraction(1, 2), 6: Fraction(1, 2)},
            )

    def test_single_candidate_assignment_covers_its_public_result(self):
        x = Leaf("x", 1)
        report = accept(x, {}, [{"x": False}])
        self.assertFalse(report.leaks)
        self.assertEqual(report.covered_public_results, frozenset({False}))

    def test_duplicate_candidate_assignments_do_not_break_indexing(self):
        # 等成本叶节点下，OR 的三种 True 赋值成本分布完全相同；
        # 重复候选用于验证组内索引在重复字典下仍然稳定。
        x, y = Leaf("x", 2), Leaf("y", 2)
        tree = OR(x, y)
        report = accept(
            tree,
            {},
            [
                {"x": True, "y": False},
                {"x": True, "y": False},
                {"x": False, "y": True},
            ],
        )
        self.assertEqual(len(report.groups[True]), 3)
        self.assertFalse(report.leaks)
        for evaluation in report.evaluations.values():
            self.assertEqual(
                evaluation.distribution, {2: Fraction(1, 2), 4: Fraction(1, 2)}
            )


class AcceptanceInputValidationTest(unittest.TestCase):
    def test_empty_secret_assignments_rejected(self):
        x = Leaf("x", 1)
        with self.assertRaises(ValueError):
            accept(x, {}, [])

    def test_overlap_between_public_and_secret_rejected(self):
        x = Leaf("x", 1)
        with self.assertRaises(ValueError):
            accept(x, {"x": True}, [{"x": False}])

    def test_missing_variables_rejected(self):
        x, y = Leaf("x", 1), Leaf("y", 2)
        with self.assertRaises(ValueError):
            accept(AND(x, y), {}, [{"x": True}])

    def test_unknown_variables_rejected(self):
        x = Leaf("x", 1)
        with self.assertRaises(ValueError):
            accept(x, {}, [{"x": True, "ghost": False}])

    def test_secret_assignment_enumeration(self):
        x, y = Leaf("x", 1), Leaf("y", 2)
        secrets = secret_assignments_for(AND(x, y), ["x", "y"])
        self.assertEqual(
            secrets,
            (
                {"x": False, "y": False},
                {"x": False, "y": True},
                {"x": True, "y": False},
                {"x": True, "y": True},
            ),
        )

    def test_enumeration_rejects_duplicates_and_unknown_variables(self):
        x = Leaf("x", 1)
        with self.assertRaises(ValueError):
            secret_assignments_for(x, ["x", "x"])
        with self.assertRaises(ValueError):
            secret_assignments_for(x, ["nope"])


if __name__ == "__main__":
    unittest.main()
