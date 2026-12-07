"""树模型、精确度量、序列化与脚本化公平位流测试。"""

import json
import unittest
from fractions import Fraction

from noise_table import (
    Leaf,
    Node,
    Spec,
    compute_metrics,
    sample_tree,
    tree_depth,
    tree_from_dict,
    tree_to_dict,
    verify_tree,
)


def interleave_retry_tree() -> Node:
    """根左 = 深度 1 的重试叶；根右 = 两个深度 2 的类别叶 (0,1)。

    L=2 网格下：n0=n1=1, retry_units=2, N=2, K=6, B=K/N=3。
    """
    return Node(
        Leaf.retry(),
        Node(Leaf.category(0), Leaf.category(1)),
    )


class ScriptedBits:
    """按给定顺序返回 0/1 的确定性位源（本地合成，无随机源）。"""

    def __init__(self, bits):
        self.bits = list(bits)
        self.pos = 0

    def __call__(self) -> int:
        if self.pos >= len(self.bits):
            raise AssertionError(f"脚本位流耗尽：已用 {self.pos} 位")
        bit = self.bits[self.pos]
        self.pos += 1
        return bit


class TestExactMetrics(unittest.TestCase):
    def test_simple_two_leaf_tree(self):
        tree = Node(Leaf.category(0), Leaf.category(1))
        spec = Spec(
            targets=(Fraction(1, 2), Fraction(1, 2)),
            tolerances=(Fraction(0), Fraction(0)),
            max_depth=1,
        )
        m = compute_metrics(tree, 2, 1)
        self.assertEqual(m.counts, [1, 1])
        self.assertEqual(m.retry_units, 0)
        self.assertEqual(m.N, 2)
        self.assertEqual(m.K, 2)  # 两个深度 1、单位 1 的叶子
        self.assertEqual(m.mass_sum, Fraction(1))
        self.assertEqual(m.acceptance, Fraction(1))
        self.assertEqual(m.probabilities, [Fraction(1, 2), Fraction(1, 2)])
        self.assertEqual(m.bits_per_attempt, Fraction(1))
        self.assertEqual(m.expected_bits, Fraction(1))
        self.assertEqual(tree_depth(tree), 1)
        report = verify_tree(tree, spec)
        self.assertTrue(report.accepted, report.issues)

    def test_interleaved_retry_metrics_and_restart_probability(self):
        tree = interleave_retry_tree()
        spec = Spec(
            targets=(Fraction(1, 2), Fraction(1, 2)),
            tolerances=(Fraction(0), Fraction(0)),
            max_depth=2,
        )
        m = compute_metrics(tree, 2, 2)
        # 重试叶 d=1 占 2 个网格槽；两个类别叶 d=2 各占 1 槽
        self.assertEqual(m.counts, [1, 1])
        self.assertEqual(m.retry_units, 2)
        self.assertEqual(m.N, 2)
        self.assertEqual(m.K, 6)
        self.assertEqual(m.q, [Fraction(1, 4), Fraction(1, 4)])
        self.assertEqual(m.retry_mass, Fraction(1, 2))
        self.assertEqual(m.acceptance, Fraction(1, 2))
        # 重试重归一化后仍是 (1/2, 1/2)
        self.assertEqual(m.probabilities, [Fraction(1, 2), Fraction(1, 2)])
        # 单次尝试期望 3/2 位；接受率 1/2；计入重试后 B = (3/2)/(1/2) = 3
        self.assertEqual(m.bits_per_attempt, Fraction(3, 2))
        self.assertEqual(m.expected_bits, Fraction(3))
        report = verify_tree(tree, spec)
        self.assertTrue(report.accepted, report.issues)
        self.assertTrue(report.kraft_ok)
        self.assertTrue(report.depth_ok)

    def test_rare_retry_fraction(self):
        # (1/7,6/7) L=3 的最优结构：cat1@d1(4槽)+cat1@d2(2槽)，
        # cat0@d3(1槽) 与 retry@d3(1槽)
        tree = Node(
            Leaf.category(1),
            Node(
                Leaf.category(1),
                Node(Leaf.category(0), Leaf.retry()),
            ),
        )
        m = compute_metrics(tree, 2, 3)
        self.assertEqual(m.counts, [1, 6])
        self.assertEqual(m.retry_units, 1)
        self.assertEqual(m.N, 7)
        self.assertEqual(m.K, 14)
        self.assertEqual(m.probabilities, [Fraction(1, 7), Fraction(6, 7)])
        self.assertEqual(m.expected_bits, Fraction(2))


class TestScriptedBitWalk(unittest.TestCase):
    def setUp(self):
        self.tree = interleave_retry_tree()

    def test_direct_paths(self):
        self.assertEqual(sample_tree(self.tree, ScriptedBits([1, 0])), (0, 2))
        self.assertEqual(sample_tree(self.tree, ScriptedBits([1, 1])), (1, 2))

    def test_one_restart_then_success(self):
        # 第 1 位走根左 -> 重试（消耗 1 位）；重新开始后 1,0 -> 类别 0
        category, bits = sample_tree(self.tree, ScriptedBits([0, 1, 0]))
        self.assertEqual(category, 0)
        self.assertEqual(bits, 3)

    def test_two_consecutive_restarts_interleaved(self):
        # 两次根左重试各消耗 1 位，第三次尝试 1,1 -> 类别 1，共 4 位
        category, bits = sample_tree(self.tree, ScriptedBits([0, 0, 1, 1]))
        self.assertEqual(category, 1)
        self.assertEqual(bits, 4)

    def test_bit_source_must_be_fair(self):
        with self.assertRaises(ValueError):
            sample_tree(self.tree, ScriptedBits([2]))


class TestSerialization(unittest.TestCase):
    def test_roundtrip_nested(self):
        tree = Node(
            Leaf.retry(),
            Node(Leaf.category(0), Node(Leaf.category(1), Leaf.retry())),
        )
        data = tree_to_dict(tree)
        text = json.dumps(data)  # 必须是纯 JSON 友好结构
        restored = tree_from_dict(json.loads(text))
        self.assertEqual(tree_to_dict(restored), data)
        m1 = compute_metrics(tree, 2, 3)
        m2 = compute_metrics(restored, 2, 3)
        self.assertEqual(m1.K, m2.K)
        self.assertEqual(m1.probabilities, m2.probabilities)

    def test_leaf_validation(self):
        with self.assertRaises(ValueError):
            Leaf.category(-1)
        with self.assertRaises(ValueError):
            Leaf(kind="unknown")
        with self.assertRaises(ValueError):
            Leaf(kind="retry", index=0)


class TestStructureRejection(unittest.TestCase):
    def test_depth_violation_rejected(self):
        # L=1 却出现深度 2 的叶子
        tree = Node(Leaf.category(0), Node(Leaf.category(1), Leaf.retry()))
        spec = Spec(
            targets=(Fraction(1, 2), Fraction(1, 2)),
            tolerances=(Fraction(0), Fraction(0)),
            max_depth=1,
        )
        report = verify_tree(tree, spec)
        self.assertFalse(report.accepted)
        self.assertFalse(report.depth_ok)
        self.assertTrue(any("超过 max_depth" in s for s in report.issues))

    def test_unknown_label_rejected(self):
        tree = Node(Leaf.category(0), Leaf.category(9))
        spec = Spec(
            targets=(Fraction(1, 2), Fraction(1, 2)),
            tolerances=(Fraction(1), Fraction(1)),
            max_depth=1,
        )
        report = verify_tree(tree, spec)
        self.assertFalse(report.no_unknown_labels)
        self.assertFalse(report.accepted)

    def test_all_retry_rejected(self):
        spec = Spec(
            targets=(Fraction(1),),
            tolerances=(Fraction(0),),
            max_depth=3,
        )
        report = verify_tree(Leaf.retry(), spec)
        self.assertFalse(report.acceptance_positive)
        self.assertFalse(report.accepted)
        self.assertTrue(any("永远无法产出" in s for s in report.issues))


if __name__ == "__main__":
    unittest.main()
