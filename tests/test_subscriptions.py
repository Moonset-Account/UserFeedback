"""订阅表达式短路语义与 build_tree 端到端集成测试。

全部使用本地合成事件，不包含任何真实系统或利用性载荷。
"""

from __future__ import annotations

import unittest
from fractions import Fraction

from routing_tree import (
    AccessRecorder,
    all_of,
    any_of,
    attribute_equals,
    attribute_in,
    build_tree,
    explain,
    labels_for_events,
    negate,
    route,
)


class TestShortCircuit(unittest.TestCase):
    def test_all_of_short_circuits_after_first_failure(self) -> None:
        predicate = all_of(attribute_equals("region", "cn"), attribute_equals("tier", "vip"))
        recorder = AccessRecorder({"region": "us", "tier": "vip"}, [])
        self.assertFalse(predicate(recorder))
        # 第一个条件已为假，tier 不应被读取。
        self.assertEqual(recorder.reads, ["region"])

    def test_all_of_reads_everything_when_true(self) -> None:
        predicate = all_of(attribute_equals("region", "cn"), attribute_equals("tier", "vip"))
        recorder = AccessRecorder({"region": "cn", "tier": "vip"}, [])
        self.assertTrue(predicate(recorder))
        self.assertEqual(recorder.reads, ["region", "tier"])

    def test_any_of_short_circuits_after_first_success(self) -> None:
        predicate = any_of(attribute_equals("a", 1), attribute_equals("b", 2))
        recorder = AccessRecorder({"a": 1, "b": 2}, [])
        self.assertTrue(predicate(recorder))
        self.assertEqual(recorder.reads, ["a"])

    def test_negate_and_in(self) -> None:
        not_vip = negate(attribute_in("tier", ["vip", "svip"]))
        self.assertTrue(not_vip({"tier": "normal"}))
        self.assertFalse(not_vip({"tier": "vip"}))

    def test_nested_combinators(self) -> None:
        predicate = all_of(
            attribute_equals("region", "cn"),
            any_of(attribute_equals("tier", "vip"), attribute_equals("flag", 1)),
        )
        recorder = AccessRecorder({"region": "cn", "tier": "vip", "flag": 0}, [])
        self.assertTrue(predicate(recorder))
        self.assertEqual(recorder.reads, ["region", "tier"])  # OR 在首个为真处短路

        failed = AccessRecorder({"region": "eu", "tier": "svip", "flag": 1}, [])
        self.assertFalse(predicate(failed))
        self.assertEqual(failed.reads, ["region"])  # 外层 AND 短路

        exhausted = AccessRecorder({"region": "cn", "tier": "x", "flag": 1}, [])
        self.assertTrue(predicate(exhausted))
        self.assertEqual(exhausted.reads, ["region", "tier", "flag"])


class TestLabelsForEvents(unittest.TestCase):
    def test_recipient_sets_including_empty_group(self) -> None:
        events = [
            {"region": "cn", "tier": "vip"},
            {"region": "cn", "tier": "normal"},
            {"region": "eu", "tier": "vip"},
            {"region": "eu", "tier": "normal"},
        ]
        subscriptions = {
            "cn-news": all_of(attribute_equals("region", "cn"),
                              attribute_in("tier", ["vip", "normal"])),
            "vip-only": attribute_equals("tier", "vip"),
        }
        labels = labels_for_events(events, subscriptions)
        self.assertEqual(labels[0], frozenset(["cn-news", "vip-only"]))
        self.assertEqual(labels[1], frozenset(["cn-news"]))
        self.assertEqual(labels[2], frozenset(["vip-only"]))
        self.assertEqual(labels[3], frozenset())  # 无任何订阅命中也是合法标签


class TestEndToEnd(unittest.TestCase):
    def test_subscriptions_feed_into_optimal_tree(self) -> None:
        domains = {"region": ("cn", "eu", "us"), "tier": ("vip", "normal")}
        # 可行模式：6 种组合中只放 5 个，(us, vip) 被消息模式排除。
        events = [
            {"region": "cn", "tier": "vip"},
            {"region": "cn", "tier": "normal"},
            {"region": "eu", "tier": "vip"},
            {"region": "eu", "tier": "normal"},
            {"region": "us", "tier": "normal"},
        ]
        subscriptions = {
            "cn-news": attribute_equals("region", "cn"),
            "vip-only": all_of(
                negate(attribute_equals("region", "us")),
                attribute_equals("tier", "vip"),
            ),
        }
        labels = labels_for_events(events, subscriptions)
        weights = [Fraction(1, 2), Fraction(2), Fraction(3), Fraction(1, 3), Fraction(0)]
        costs = {"region": Fraction(1, 4), "tier": Fraction(2, 3)}

        tree = build_tree(domains, events, labels, weights, costs)

        # 每个可行事件的路由结果必须等于全部订阅的真实匹配集合。
        for event, expected in zip(events, labels):
            self.assertEqual(route(tree, event), expected)

        # 零权重事件同样被精确路由。
        self.assertEqual(route(tree, {"region": "us", "tier": "normal"}), frozenset())

        # 被排除的组合只有在树继续读取的节点上命中缺失分支时才会被识别。
        # 构造结构确定的例子：两个事件 region 相同、tier 不同，树必须读 tier。
        from routing_tree import InfeasibleEventError, Node

        sparse_domains = {"region": ("cn", "eu", "us"), "tier": ("vip", "normal")}
        sparse_events = [
            {"region": "cn", "tier": "vip"},
            {"region": "cn", "tier": "normal"},
        ]
        sparse_tree = build_tree(
            sparse_domains, sparse_events,
            [frozenset(["a"]), frozenset(["b"])],
        )
        assert isinstance(sparse_tree, Node)
        self.assertEqual(sparse_tree.attribute, "tier")
        # region='us' 在根的 region 分支上不存在（若根读 region），
        # 或在 tier 叶子之后未被读取；这里至少保证下面的缺失分支报错成立：
        # cn 下 tier 的两个取值都可行，改用域内缺失的 region 取值验证。
        # 由于根确定读 tier，再补一个 region 必需的小例子验证 region 缺失分支。
        region_domains = {"region": ("cn", "eu", "us"), "tier": ("vip", "normal")}
        region_events = [
            {"region": "cn", "tier": "vip"},
            {"region": "eu", "tier": "vip"},
        ]
        region_tree = build_tree(
            region_domains, region_events,
            [frozenset(["a"]), frozenset(["b"])],
        )
        assert isinstance(region_tree, Node)
        self.assertEqual(region_tree.attribute, "region")
        with self.assertRaises(InfeasibleEventError):
            route(region_tree, {"region": "us", "tier": "vip"})

        # 决策轨迹里每一步的取值与成本都可解释，且成本为精确分数。
        info = explain(tree, events[0])
        self.assertEqual(info["label"], labels[0])
        self.assertIsInstance(info["cost"], Fraction)
        self.assertEqual(len(info["path"]), len(info["read"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
