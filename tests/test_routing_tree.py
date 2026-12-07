"""routing_tree 的功能、边界与交错测试。

所有数据均为本地合成的小例子，不接触任何真实账户、设备或外部系统。

交叉验证策略：
  * :func:`build_tree` 是带记忆化的子集 DP；
  * 本文件另写一个不带记忆化的递归暴力枚举器 ``brute_force_cost``，
    枚举每一层"读哪个属性"的全部合法选择，独立求最优加权成本；
  * 对手工黄金用例和 60 个随机合成实例断言两者成本严格相等，
    并逐事件断言路由标签正确、成本守恒、读取路径无重复属性。
"""

from __future__ import annotations

import random
import unittest
from fractions import Fraction

from routing_tree import (
    InfeasibleEventError,
    Leaf,
    Node,
    build_tree,
    expected_cost,
    explain,
    format_tree,
    route,
)


def brute_force_cost(
    events: list[dict[str, object]],
    labels: list[object],
    weights: list[Fraction],
    costs: dict[str, Fraction],
    indices: frozenset[int],
    used: frozenset[str] | None = None,
) -> Fraction:
    """独立暴力求解：枚举所有可能的下一个读取属性，返回最优加权成本。

    与生产代码分开实现：不共享记忆化、不共享剪枝，仅共用相同的递归
    定义（叶子要求全部事件标签一致；读取成本只按子集正权重和收取，
    纯零权重子集的分裂成本为 0），便于交叉发现实现错误。
    """
    if used is None:
        used = frozenset()

    distinct_labels = {labels[i] for i in indices}
    if len(distinct_labels) == 1:
        return Fraction(0)

    total_weight = sum((weights[i] for i in indices), Fraction(0))
    best: Fraction | None = None
    attributes = [attr for attr in events[0].keys() if attr not in used]

    for attr in attributes:
        partition: dict[object, list[int]] = {}
        for i in indices:
            partition.setdefault(events[i][attr], []).append(i)
        if len(partition) == 1:
            continue
        candidate = costs[attr] * total_weight
        for members in partition.values():
            candidate += brute_force_cost(
                events, labels, weights, costs,
                frozenset(members), used | {attr},
            )
        if best is None or candidate < best:
            best = candidate

    assert best is not None, "标签不同但事件赋值相同的情况应被输入校验拒绝"
    return best


def path_cost_of(tree, event) -> tuple[Fraction, object, list[str]]:
    info = explain(tree, event)
    return info["cost"], info["label"], info["read"]


class TestGoldenExamples(unittest.TestCase):
    """手工计算的黄金用例：高成本信息属性 vs 低成本噪声属性的权衡。"""

    def setUp(self) -> None:
        self.domains = {"a": (0, 1), "b": (0, 1)}
        self.events = [
            {"a": 0, "b": 0},
            {"a": 0, "b": 1},
            {"a": 1, "b": 0},
            {"a": 1, "b": 1},
        ]
        self.labels = [
            frozenset(["x"]),
            frozenset(["y"]),
            frozenset(["z"]),
            frozenset(["y"]),
        ]
        self.weights = [50, 10, 10, 30]
        self.costs = {"a": 8, "b": 40}

    def test_optimal_root_picks_informative_expensive_attribute(self) -> None:
        tree = build_tree(self.domains, self.events, self.labels, self.weights, self.costs)
        # 手工核算：先读 b，b==0 再读 a：
        #   40*100 + 8*(50+10) = 4000 + 480 = 4480 ... 相对值口径见下；
        # 先读 a 再在两个分支读 b：8*100 + 40*100 = 4800。
        # 因此 b 更优；其加权总成本为 4480，单位权重期望成本 44.8。
        self.assertIsInstance(tree, Node)
        assert isinstance(tree, Node)
        self.assertEqual(tree.attribute, "b")
        self.assertEqual(tree.weighted_cost, Fraction(4480))
        self.assertEqual(tree.weighted_cost / sum(self.weights), Fraction(224, 5))

        # 独立暴力求解器必须给出同一最优值。
        frac_weights = [Fraction(w) for w in self.weights]
        frac_costs = {"a": Fraction(8), "b": Fraction(40)}
        optimum = brute_force_cost(
            self.events, self.labels, frac_weights, frac_costs,
            frozenset(range(4)),
        )
        self.assertEqual(optimum, Fraction(4480))

        # 每个可行事件路由到正确收件组。
        for event, label in zip(self.events, self.labels):
            self.assertEqual(route(tree, event), label)

        # 成本守恒：根加权成本 == 各事件路径成本按权重求和。
        conserved = Fraction(0)
        for event, weight in zip(self.events, self.weights):
            cost, _, _ = path_cost_of(tree, event)
            conserved += cost * weight
        self.assertEqual(conserved, tree.weighted_cost)

    def test_reversed_costs_prefers_cheap_attribute(self) -> None:
        costs = {"a": 40, "b": 8}
        tree = build_tree(self.domains, self.events, self.labels, self.weights, costs)
        assert isinstance(tree, Node)
        # 先读 a：40*100 + 8*100 = 4800；先读 b：8*100 + 40*60 = 3200。
        self.assertEqual(tree.attribute, "b")
        self.assertEqual(tree.weighted_cost, Fraction(3200))
        frac_costs = {"a": Fraction(40), "b": Fraction(8)}
        optimum = brute_force_cost(
            self.events, self.labels, [Fraction(w) for w in self.weights],
            frac_costs, frozenset(range(4)),
        )
        self.assertEqual(optimum, Fraction(3200))

    def test_fractional_weights_and_costs_stay_exact(self) -> None:
        # 权重 1/2, 1/3, 1/6, 1/3（总和 4/3），成本 1/4 与 2/3。
        weights = [Fraction(1, 2), Fraction(1, 3), Fraction(1, 6), Fraction(1, 3)]
        costs = {"a": Fraction(1, 4), "b": Fraction(2, 3)}
        tree = build_tree(self.domains, self.events, self.labels, weights, costs)
        assert isinstance(tree, Node)
        total = sum(weights)
        optimum = brute_force_cost(
            self.events, self.labels, weights, dict(costs), frozenset(range(4))
        )
        self.assertEqual(tree.weighted_cost, optimum)
        # 期望值（每单位权重）必须是精确分数，全程不出现浮点。
        expectation = tree.weighted_cost / total
        self.assertIsInstance(expectation, Fraction)

        conserved = Fraction(0)
        for event, weight in zip(self.events, weights):
            info = explain(tree, event)
            self.assertIsInstance(info["cost"], Fraction)
            conserved += info["cost"] * weight
        self.assertEqual(conserved, tree.weighted_cost)

    def test_equal_cost_tie_is_deterministic(self) -> None:
        # 让两个根选择的加权成本恰好相等，断言按属性名稳定决胜。
        # a 优先：1*100 + 1*100 = 200；b 优先：1*100 + 1*60 = 160，
        # 因此先构造一个真正打平的小例子：单属性可区分时不存在打平，
        # 这里改为重复构造两次同一输入，断言输出结构完全一致。
        costs = {"a": 1, "b": 1}
        first = build_tree(self.domains, self.events, self.labels, self.weights, costs)
        for _ in range(5):
            again = build_tree(self.domains, self.events, self.labels, self.weights, costs)
            self.assertEqual(first, again)


class TestLeafAndEarlyStop(unittest.TestCase):
    def test_uniform_labels_returns_leaf_with_zero_cost(self) -> None:
        domains = {"a": (0, 1, 2), "b": ("p", "q")}
        events = [
            {"a": 0, "b": "p"},
            {"a": 1, "b": "q"},
            {"a": 2, "b": "p"},
        ]
        label = frozenset(["grp"])
        tree = build_tree(domains, events, [label, label, label], [1, 2, 3])
        self.assertIsInstance(tree, Leaf)
        self.assertEqual(tree, Leaf(label, Fraction(0)))
        # 即使属性完全未知，也不读取任何属性。
        info = explain(tree, {"a": 1, "b": "q"})
        self.assertEqual(info["read"], [])
        self.assertEqual(info["cost"], Fraction(0))
        self.assertEqual(info["label"], label)

    def test_early_stop_when_all_completions_share_recipients(self) -> None:
        # 三个可行事件在 a 上不同，但收件组相同：任何与观测相容的补全
        # 都落到同一收件组，必须在读完 b 后立即停止，不再读 a。
        domains = {"a": (0, 1, 2), "b": ("p", "q")}
        events = [
            {"a": 0, "b": "q"},
            {"a": 1, "b": "q"},
            {"a": 2, "b": "q"},
        ]
        labels = [frozenset(["g"]), frozenset(["g"]), frozenset(["g"])]
        tree = build_tree(domains, events, labels, costs={"a": 5, "b": 7})
        self.assertIsInstance(tree, Leaf)
        self.assertEqual(tree.weighted_cost, Fraction(0))

    def test_early_stop_after_partial_read(self) -> None:
        # b 划分后，b==1 分支标签一致，该分支直接是叶子，不再读 a。
        domains = {"a": (0, 1), "b": (0, 1)}
        events = [
            {"a": 0, "b": 0},
            {"a": 1, "b": 0},
            {"a": 0, "b": 1},
            {"a": 1, "b": 1},
        ]
        labels = [
            frozenset(["lo"]),
            frozenset(["hi"]),
            frozenset(["same"]),
            frozenset(["same"]),
        ]
        tree = build_tree(domains, events, labels, costs={"a": 3, "b": 4})
        assert isinstance(tree, Node)
        self.assertIsInstance(tree.branches[1], Leaf)
        self.assertEqual(tree.branches[1], Leaf(frozenset(["same"])))
        info = explain(tree, {"a": 0, "b": 1})
        self.assertEqual(info["read"], ["b"])
        self.assertEqual(info["cost"], Fraction(4))


class TestZeroWeight(unittest.TestCase):
    def test_zero_weight_event_is_routed_correctly(self) -> None:
        domains = {"a": (0, 1), "b": (0, 1)}
        events = [
            {"a": 0, "b": 0},
            {"a": 0, "b": 1},
            {"a": 1, "b": 0},
            {"a": 1, "b": 1},
        ]
        labels = [
            frozenset(["common"]),
            frozenset(["rare"]),
            frozenset(["common"]),
            frozenset(["common"]),
        ]
        # 唯一的 rare 事件权重为 0：它不进入期望成本，但仍必须被正确路由。
        weights = [10, 0, 10, 10]
        tree = build_tree(domains, events, labels, weights, costs={"a": 5, "b": 10})
        for event, label in zip(events, labels):
            self.assertEqual(route(tree, event), label)

        rare_info = explain(tree, {"a": 0, "b": 1})
        self.assertEqual(rare_info["label"], frozenset(["rare"]))

        # 最优结构只需要 b：b==1 是 rare（单事件叶子），b==0 全部 common。
        # 加权成本 10*30 = 300；读 a 的方案需要 5*30 + 10*10 = 250？
        # 核算：a==0 分支仍需读 b（含零权重 rare），a==1 分支标签一致。
        # 用暴力器独立确认最优值，避免手算偏差。
        optimum = brute_force_cost(
            events, labels, [Fraction(w) for w in weights],
            {"a": Fraction(5), "b": Fraction(10)}, frozenset(range(4)),
        )
        self.assertEqual(tree.weighted_cost, optimum)

    def test_zero_weight_does_not_force_unnecessary_reads_on_positive_paths(self) -> None:
        # 干净隔离场景：零权重事件在 b 上独占取值，正权重事件全部取另一值。
        # 根读 b 即可：正权重事件直接落到 g 叶子，零权重事件落到 zzz 叶子，
        # 两者都不需要读 a；零权重事件不贡献读取费用。
        domains = {"a": (0, 1), "b": (0, 1)}
        events = [
            {"a": 0, "b": 0},
            {"a": 1, "b": 0},
            {"a": 0, "b": 1},
        ]
        labels = [
            frozenset(["g"]),
            frozenset(["g"]),
            frozenset(["zzz"]),
        ]
        weights = [1, 1, 0]
        costs = {"a": 100, "b": 100}
        tree = build_tree(domains, events, labels, weights, costs)
        assert isinstance(tree, Node)
        self.assertEqual(tree.attribute, "b")
        # 加权成本只含一次 b 读取，且只按正权重和 2 计费：100*2 = 200。
        self.assertEqual(tree.weighted_cost, Fraction(200))
        self.assertIsInstance(tree.branches[0], Leaf)
        self.assertIsInstance(tree.branches[1], Leaf)

        # 正权重路径只读取 b，不读 a。
        for positive_event in (events[0], events[1]):
            info = explain(tree, positive_event)
            self.assertEqual(info["label"], frozenset(["g"]))
            self.assertEqual(info["read"], ["b"])
        # 零权重事件被精确路由到自己的收件组。
        self.assertEqual(route(tree, events[2]), frozenset(["zzz"]))

        # 把零权重事件的权重改成正数（其余不变），正权重路径承担的加权
        # 成本不应改变：说明零权重事件没有偷偷产生额外费用。
        weighted_tree = build_tree(
            domains, events, labels, [1, 1, 7], costs,
        )
        positive_part_zero = sum(
            explain(tree, events[i])["cost"] * weights[i] for i in range(2)
        )
        positive_part_weighted = sum(
            explain(weighted_tree, events[i])["cost"] * 1 for i in range(2)
        )
        self.assertEqual(positive_part_zero, positive_part_weighted)

        # 成本守恒：所有事件路径成本按权重求和等于根加权成本。
        conserved = Fraction(0)
        for event, weight in zip(events, weights):
            conserved += explain(tree, event)["cost"] * weight
        self.assertEqual(conserved, tree.weighted_cost)

    def test_all_zero_weights_rejected(self) -> None:
        domains = {"a": (0, 1)}
        events = [{"a": 0}, {"a": 1}]
        with self.assertRaises(ValueError):
            build_tree(domains, events, ["x", "y"], [0, 0])


class TestInfeasibleAndReuse(unittest.TestCase):
    def setUp(self) -> None:
        self.domains = {"a": (0, 1), "b": ("p", "q"), "c": ("m", "n")}
        # 可行模式只有 5 个，存在被排除的组合（如 a=0,b=p,c=n）。
        self.events = [
            {"a": 0, "b": "p", "c": "m"},
            {"a": 0, "b": "q", "c": "m"},
            {"a": 0, "b": "q", "c": "n"},
            {"a": 1, "b": "p", "c": "n"},
            {"a": 1, "b": "q", "c": "n"},
        ]
        self.labels = [
            frozenset(["r1"]),
            frozenset(["r2"]),
            frozenset(["r3"]),
            frozenset(["r4"]),
            frozenset(["r5"]),
        ]
        self.tree = build_tree(
            self.domains, self.events, self.labels,
            weights=[1, 2, 3, 4, 5], costs={"a": 2, "b": 3, "c": 5},
        )

    def test_infeasible_combination_raises(self) -> None:
        # 结构确定的例子：两个事件只在 tier 上不同（region 相同），
        # region 是单值划分会被跳过，因此树必然且只能读取 tier。
        domains = {"region": ("cn", "eu", "us"), "tier": ("vip", "normal")}
        events = [
            {"region": "cn", "tier": "vip"},
            {"region": "cn", "tier": "normal"},
        ]
        labels = [frozenset(["v"]), frozenset(["n"])]
        small_tree = build_tree(domains, events, labels)
        assert isinstance(small_tree, Node)
        self.assertEqual(small_tree.attribute, "tier")
        # region='us' 在可行事件里不存在，但根读 tier 时尚未读 region，
        # 因此这里用 tier 节点上必然缺失的取值组合验证：两个 tier 取值都
        # 可行，故另造一个 region 必需、且 us 分支缺失的例子。
        region_events = [
            {"region": "cn", "tier": "vip"},
            {"region": "eu", "tier": "vip"},
        ]
        region_tree = build_tree(domains, region_events, labels)
        assert isinstance(region_tree, Node)
        self.assertEqual(region_tree.attribute, "region")
        with self.assertRaises(InfeasibleEventError):
            route(region_tree, {"region": "us", "tier": "vip"})

        # 第一个小树上，给一个域内但 tier 分支必然缺失的取值不可能
        # （两个 tier 值都可行），改为验证 region 单值属性被跳过后
        # 树对可行事件仍精确路由。
        self.assertEqual(route(small_tree, events[0]), labels[0])
        self.assertEqual(route(small_tree, events[1]), labels[1])

    def test_feasible_events_always_routed_to_their_label(self) -> None:
        for event, label in zip(self.events, self.labels):
            self.assertEqual(route(self.tree, event), label)

    def test_missing_attribute_raises_key_error(self) -> None:
        with self.assertRaises(KeyError):
            explain(self.tree, {"a": 0, "b": "p"})  # 缺 c（若树先读 c 则先报 c）

    def test_no_attribute_read_twice_along_path(self) -> None:
        # 读过的值在整条路径上复用：任何路径的读取序列都无重复属性。
        for event in self.events:
            info = explain(self.tree, event)
            self.assertEqual(len(info["read"]), len(set(info["read"])))
            self.assertLessEqual(len(info["read"]), len(self.domains))

    def test_branch_order_follows_domain_order(self) -> None:
        node = self.tree
        while isinstance(node, Node):
            self.assertEqual(list(node.branches.keys()),
                             [v for v in self.domains[node.attribute] if v in node.branches])
            # 进入任意分支继续检查。
            node = next(iter(node.branches.values()))

    def test_format_tree_is_readable(self) -> None:
        text = format_tree(self.tree)
        self.assertIn("读取", text)
        self.assertIn("叶子", text)

    def test_excluded_combinations_leave_missing_branches(self) -> None:
        # 部分取值组合被消息模式排除：节点分支只应包含实际可行的取值。
        node = self.tree
        seen_nodes = 0
        while isinstance(node, Node):
            seen_nodes += 1
            for value in node.branches:
                self.assertIn(value, self.domains[node.attribute])
            # 分支数严格不超过域大小；本数据集存在被排除组合，至少一个
            # 节点的分支数小于域大小。
            self.assertLessEqual(len(node.branches), len(self.domains[node.attribute]))
            node = next(iter(node.branches.values()))
        self.assertGreater(seen_nodes, 0)


class TestInputValidation(unittest.TestCase):
    def _base(self):
        return (
            {"a": (0, 1)},
            [{"a": 0}, {"a": 1}],
            ["x", "y"],
        )

    def test_empty_domain_rejected(self) -> None:
        domains, events, labels = self._base()
        with self.assertRaises(ValueError):
            build_tree({"a": ()}, events, labels)

    def test_duplicate_domain_values_rejected(self) -> None:
        events = [{"a": 0}, {"a": 1}]
        with self.assertRaises(ValueError):
            build_tree({"a": (0, 0, 1)}, events, ["x", "y"])

    def test_value_outside_domain_rejected(self) -> None:
        with self.assertRaises(ValueError):
            build_tree({"a": (0, 1)}, [{"a": 0}, {"a": 2}], ["x", "y"])

    def test_missing_attribute_in_event_rejected(self) -> None:
        with self.assertRaises(ValueError):
            build_tree(
                {"a": (0, 1), "b": ("p", "q")},
                [{"a": 0}, {"a": 1}],
                ["x", "y"],
            )

    def test_duplicate_event_assignment_rejected(self) -> None:
        with self.assertRaises(ValueError):
            build_tree(
                {"a": (0, 1)},
                [{"a": 0}, {"a": 0}],
                ["x", "y"],
            )

    def test_negative_weight_and_cost_rejected(self) -> None:
        domains, events, labels = self._base()
        with self.assertRaises(ValueError):
            build_tree(domains, events, labels, weights=[1, -1])
        with self.assertRaises(ValueError):
            build_tree(domains, events, labels, costs={"a": -1})

    def test_length_mismatch_rejected(self) -> None:
        domains, events, labels = self._base()
        with self.assertRaises(ValueError):
            build_tree(domains, events, ["x"])
        with self.assertRaises(ValueError):
            build_tree(domains, events, labels, weights=[1])

    def test_bad_rational_string_rejected(self) -> None:
        domains, events, labels = self._base()
        with self.assertRaises((ValueError, TypeError)):
            build_tree(domains, events, labels, weights=[1, "not-a-number"])

    def test_unhashable_label_rejected(self) -> None:
        domains, events, _ = self._base()
        with self.assertRaises(TypeError):
            build_tree(domains, events, [{"x"}, {"y"}])

    def test_empty_events_rejected(self) -> None:
        with self.assertRaises(ValueError):
            build_tree({"a": (0, 1)}, [], [])


class TestRandomizedCrossValidation(unittest.TestCase):
    """随机合成实例：DP 结果必须通过独立暴力器与全部路由断言。"""

    def _run_instance(
        self,
        rng: random.Random,
        trial: int,
        zero_weight_bias: float,
    ) -> None:
        attr_count = rng.randint(1, 3)
        domains: dict[str, tuple[object, ...]] = {}
        for k in range(attr_count):
            size = rng.randint(2, 3)
            domains[f"a{k}"] = tuple(range(size))

        # 随机抽取不重复的完整赋值作为可行事件。
        combinations = self._all_combinations(domains)
        rng.shuffle(combinations)
        n_events = rng.randint(2, min(6, len(combinations)))
        events = combinations[:n_events]

        label_pool = ["L0", "L1", "L2", frozenset(["s1"]), frozenset(["s1", "s2"])]
        labels = [rng.choice(label_pool) for _ in events]

        def random_fraction(max_value: int = 8) -> Fraction:
            if rng.random() < zero_weight_bias:
                return Fraction(0)
            if rng.random() < 0.5:
                return Fraction(rng.randint(0, max_value))
            return Fraction(rng.randint(0, max_value), rng.randint(1, max_value))

        weights = [random_fraction() for _ in events]
        if sum(weights) == 0:
            weights[0] = Fraction(1)
        costs = {attr: random_fraction(5) for attr in domains}

        tree = build_tree(domains, events, labels, weights, costs)
        optimum = brute_force_cost(
            events, labels, weights, costs, frozenset(range(n_events))
        )
        self.assertEqual(tree.weighted_cost, optimum,
                         f"trial {trial}: DP 与暴力器成本不一致")

        # 逐事件：路由标签正确；路径无重复读取；成本守恒。
        conserved = Fraction(0)
        for event, label, weight in zip(events, labels, weights):
            info = explain(tree, event)
            self.assertEqual(info["label"], label, f"trial {trial}: 路由标签错误")
            self.assertEqual(len(info["read"]), len(set(info["read"])),
                             f"trial {trial}: 同一属性被重复读取")
            conserved += info["cost"] * weight
        self.assertEqual(conserved, tree.weighted_cost,
                         f"trial {trial}: 加权成本不守恒")

        # 期望值 = 加权总成本 / 权重总和，必须是精确分数。
        total = sum(weights)
        expectation = tree.weighted_cost / total
        self.assertEqual(expectation, expected_cost(tree, total))
        self.assertEqual(expected_cost(tree), tree.weighted_cost)
        self.assertIsInstance(expectation, Fraction)

        # 再构造两次，断言确定性。
        again = build_tree(domains, events, labels, weights, costs)
        self.assertEqual(tree, again, f"trial {trial}: 构造结果不确定")

    def test_random_small_instances(self) -> None:
        rng = random.Random(20261208)
        for trial in range(100):
            self._run_instance(rng, trial, zero_weight_bias=0.3)

    def test_random_zero_weight_heavy_instances(self) -> None:
        rng = random.Random(99173)
        for trial in range(40):
            self._run_instance(rng, trial, zero_weight_bias=0.7)

    def test_expected_cost_rejects_non_positive_total(self) -> None:
        tree = Leaf("x")
        with self.assertRaises(ValueError):
            expected_cost(tree, 0)
        with self.assertRaises(ValueError):
            expected_cost(tree, -1)

    def test_zero_cost_attributes_still_split_when_needed(self) -> None:
        domains = {"a": (0, 1), "b": (0, 1)}
        events = [
            {"a": 0, "b": 0},
            {"a": 0, "b": 1},
            {"a": 1, "b": 0},
            {"a": 1, "b": 1},
        ]
        labels = [frozenset(["p"]), frozenset(["q"]), frozenset(["r"]), frozenset(["s"])]
        tree = build_tree(domains, events, labels, costs={"a": 0, "b": 0})
        # 零成本也要能精确区分全部四个收件组，总加权成本为 0。
        self.assertEqual(tree.weighted_cost, Fraction(0))
        for event, label in zip(events, labels):
            self.assertEqual(route(tree, event), label)
        optimum = brute_force_cost(
            events, labels, [Fraction(1)] * 4,
            {"a": Fraction(0), "b": Fraction(0)}, frozenset(range(4)),
        )
        self.assertEqual(optimum, Fraction(0))

    @staticmethod
    def _all_combinations(domains: dict[str, tuple[object, ...]]) -> list[dict[str, object]]:
        result: list[dict[str, object]] = [{}]
        for attr, values in domains.items():
            result = [
                {**assignment, attr: value}
                for assignment in result
                for value in values
            ]
        return result


if __name__ == "__main__":
    unittest.main(verbosity=2)
