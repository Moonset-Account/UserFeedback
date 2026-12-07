"""随机合成 DAG 的性质测试与独立交叉校验。

采样器在本文件内独立实现（不调用生产代码的执行计划枚举），通过随机
左右选择 + 叶节点记忆化模拟单次请求，再以大量样本逼近成本分布，与
生产代码给出的精确 Fraction 分布对照。全程本地离线、固定随机种子。
"""

import random
import unittest
from fractions import Fraction

from boolean_acceptance import (
    AND,
    NOT,
    OR,
    Leaf,
    accept,
    collect_nodes,
    collect_variables,
    evaluate,
    secret_assignments_for,
)

VARIABLES = ("a", "b", "c", "d")


def build_random_dag(rng):
    leaves = [Leaf(name, rng.randint(0, 5)) for name in VARIABLES]
    nodes = list(leaves)
    for _ in range(rng.randint(2, 5)):
        left = rng.choice(nodes)
        right = rng.choice(nodes)
        prob = Fraction(rng.randint(0, 4), 4)
        if rng.random() < 0.5:
            nodes.append(AND(left, right, prob))
        else:
            nodes.append(OR(left, right, prob))
        if rng.random() < 0.3:
            nodes.append(NOT(nodes[-1]))
    return nodes[-1]


def sample_once(root, assignment, rng):
    """独立参考实现：带叶节点记忆化的随机短路求值，返回 (结果, 成本)。"""
    memo_values = {}
    charged = set()
    total = 0

    def go(node):
        nonlocal total
        if node.uid in memo_values:
            return memo_values[node.uid]
        if isinstance(node, Leaf):
            if node.uid not in charged:
                charged.add(node.uid)
                total += node.cost
            result = assignment[node.name]
        elif node.__class__.__name__ == "NotNode":
            result = not go(node.operand)
        else:
            left_first = rng.random() < float(node.left_first_prob)
            first, second = (node.left, node.right) if left_first else (node.right, node.left)
            first_value = go(first)
            if node.op == "and":
                if not first_value:
                    result = False
                else:
                    result = first_value and go(second)
            else:
                if first_value:
                    result = True
                else:
                    result = first_value or go(second)
        memo_values[node.uid] = result
        return result

    return go(root), total


class RandomDagInvariantTest(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(20261208)
        self.roots = [build_random_dag(self.rng) for _ in range(6)]

    def test_collected_nodes_have_unique_uids_and_no_cycles(self):
        for root in self.roots:
            nodes = collect_nodes(root)
            self.assertEqual(len({n.uid for n in nodes}), len(nodes))

    def test_exact_distributions_are_probability_distributions(self):
        for root in self.roots:
            for bits in range(2 ** len(VARIABLES)):
                assignment = {
                    name: bool((bits >> index) & 1)
                    for index, name in enumerate(VARIABLES)
                }
                result = evaluate(root, assignment)
                self.assertEqual(sum(result.distribution.values()), Fraction(1))
                self.assertTrue(all(prob > 0 for prob in result.distribution.values()))
                self.assertEqual(result.support, tuple(sorted(result.distribution)))

    def test_monte_carlo_matches_exact_distribution(self):
        samples_per_assignment = 4000
        for root in self.roots:
            for bits in range(2 ** len(VARIABLES)):
                assignment = {
                    name: bool((bits >> index) & 1)
                    for index, name in enumerate(VARIABLES)
                }
                exact = evaluate(root, assignment)
                counts = {}
                for _ in range(samples_per_assignment):
                    sampled_result, cost = sample_once(root, assignment, self.rng)
                    self.assertEqual(sampled_result, exact.result)
                    counts[cost] = counts.get(cost, 0) + 1
                for cost, exact_prob in exact.distribution.items():
                    empirical = counts.get(cost, 0) / samples_per_assignment
                    self.assertLess(
                        abs(empirical - float(exact_prob)),
                        0.08,
                        msg=f"root={root!r} assignment={assignment} cost={cost}",
                    )
                self.assertEqual(set(counts), set(exact.distribution))

    def test_acceptance_is_consistent_across_full_secret_enumeration(self):
        # 全部变量都视为私密、公开输入为空：验收应能跑通且组划分与
        # 直接求值得到的布尔结果一致。
        for root in self.roots:
            reachable = sorted(collect_variables(root))
            report = accept(root, {}, secret_assignments_for(root, reachable))
            expected_groups = {False: 0, True: 0}
            for evaluation in report.evaluations.values():
                expected_groups[evaluation.result] += 1
            for public_result, members in report.groups.items():
                self.assertEqual(len(members), expected_groups[public_result])
            self.assertEqual(
                report.covered_public_results,
                frozenset(
                    result for result, count in expected_groups.items() if count
                ),
            )
            self.assertEqual(report.leaks, report.witness is not None)

    def test_equal_leaf_costs_still_expose_short_circuit_leakage(self):
        # 关键安全性质：即使所有叶节点成本相同，只要不同秘密赋值的短路
        # 行为不同，被触达的叶节点数量就不同，成本分布依然可区分。
        # 库必须如实报告这种额外披露，而不能被“等成本”表象误导。
        a, b = Leaf("a", 2), Leaf("b", 2)
        report = accept(AND(a, b), {}, secret_assignments_for(AND(a, b), ["a", "b"]))
        self.assertTrue(report.leaks)
        self.assertIsNotNone(report.witness)
        self.assertFalse(report.witness.public_result)
        self.assertEqual(
            report.witness.probability_difference.denominator, 2
        )

    def test_fixed_order_short_circuit_can_eliminate_leakage(self):
        # 真正的无泄露结构：固定先算公开叶且它必然短路，私密叶不可达。
        pub, secret = Leaf("p", 2), Leaf("s", 2)
        tree = OR(pub, secret, 1)
        report = accept(tree, {"p": True}, secret_assignments_for(tree, ["s"]))
        self.assertFalse(report.leaks)
        self.assertEqual(report.covered_public_results, frozenset({True}))


if __name__ == "__main__":
    unittest.main()
