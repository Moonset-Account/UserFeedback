"""换序原语与发布规划测试：相邻层交换、峰值最小化、回收与钉住语义。"""

import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ordbdd import BDD, NodeFactory, adjacent_swap, plan_reorder, equivalent  # noqa: E402


def all_assignments(variables):
    for bits in itertools.product((0, 1), repeat=len(variables)):
        yield dict(zip(variables, bits))


def build_bdd(variables, rules, factory=None):
    bdd = BDD(variables, factory=factory)
    for name, text in rules.items():
        bdd.add_rule(name, text)
    return bdd


class AdjacentSwapTest(unittest.TestCase):
    def setUp(self):
        self.factory = NodeFactory()
        self.bdd = build_bdd(
            ("a", "b", "c"),
            {"r1": "a & b | c", "r2": "a <-> c"},
            factory=self.factory,
        )

    def test_swap_updates_order_and_preserves_semantics(self):
        new_bdd, created = adjacent_swap(self.bdd, 0)
        self.assertEqual(new_bdd.variables, ("b", "a", "c"))
        self.assertEqual(set(new_bdd.roots), set(self.bdd.roots))
        self.assertTrue(equivalent(self.bdd, new_bdd))
        self.assertTrue(all(hasattr(node, "node_id") for node in created))

    def test_swap_each_boundary(self):
        b1, _ = adjacent_swap(self.bdd, 0)
        self.assertEqual(b1.variables, ("b", "a", "c"))
        b2, _ = adjacent_swap(b1, 1)
        self.assertEqual(b2.variables, ("b", "c", "a"))
        self.assertTrue(equivalent(self.bdd, b2))
        # 再交换两次回到原顺序，根节点应全部回到原始对象。
        b3, _ = adjacent_swap(b2, 1)
        b4, _ = adjacent_swap(b3, 0)
        self.assertEqual(b4.variables, self.bdd.variables)
        for name in self.bdd.roots:
            self.assertIs(b4.roots[name], self.bdd.roots[name])

    def test_shared_factory_means_common_nodes_count_once(self):
        new_bdd, _ = adjacent_swap(self.bdd, 1)  # 交换 b,c；a 层完全复用
        union = self.factory.reachable(
            list(self.bdd.roots.values()) + list(new_bdd.roots.values())
        )
        old_reach = self.factory.reachable(list(self.bdd.roots.values()))
        new_reach = self.factory.reachable(list(new_bdd.roots.values()))
        self.assertEqual(union, old_reach | new_reach)
        # 交换层之上的 a 节点在新图中原样出现（同一对象）。
        a_nodes_old = {n for n in old_reach if not n.is_terminal and n.variable == "a"}
        a_nodes_new = {n for n in new_reach if not n.is_terminal and n.variable == "a"}
        self.assertTrue(a_nodes_old & a_nodes_new)

    def test_swap_with_unused_variable_creates_nothing(self):
        factory = NodeFactory()
        bdd = build_bdd(("a", "b", "c"), {"r1": "a & b"}, factory=factory)
        before = factory.snapshot()
        # c 没有出现在任何规则里，交换 b,c 不产生新节点。
        new_bdd, created = adjacent_swap(bdd, 1)
        self.assertEqual(created, frozenset())
        self.assertEqual(factory.snapshot(), before)
        self.assertTrue(equivalent(bdd, new_bdd))

    def test_swap_index_validation(self):
        with self.assertRaises(IndexError):
            adjacent_swap(self.bdd, -1)
        with self.assertRaises(IndexError):
            adjacent_swap(self.bdd, 2)

    def test_swap_known_formula_a_and_b(self):
        """手工核对 a&b 交换 a,b 后结构变成 b 在上、a 在下。"""
        factory = NodeFactory()
        bdd = build_bdd(("a", "b"), {"r": "a & b"}, factory=factory)
        new_bdd, _ = adjacent_swap(bdd, 0)
        root = new_bdd.roots["r"]
        self.assertEqual(root.variable, "b")
        self.assertEqual(root.low, factory.FALSE)
        self.assertEqual(root.high.variable, "a")
        self.assertEqual(root.high.low, factory.FALSE)
        self.assertEqual(root.high.high, factory.TRUE)


class PlanReorderTest(unittest.TestCase):
    RULES = {
        "r1": "a & b | c",
        "r2": "a <-> c",
        "r3": "!(a & b) & (c | d)",
    }

    def setUp(self):
        self.factory = NodeFactory()
        self.bdd = build_bdd(("a", "b", "c", "d"), self.RULES, factory=self.factory)

    def test_plan_basic_fields_and_equivalence(self):
        plan = plan_reorder(self.bdd, ("d", "c", "b", "a"))
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.initial_order, ("a", "b", "c", "d"))
        self.assertEqual(plan.target_order, ("d", "c", "b", "a"))
        self.assertEqual(plan.target_bdd.variables, ("d", "c", "b", "a"))
        self.assertEqual(plan.assignments_checked, plan.swap_count * 2 ** 4)
        # 相邻交换的序列确实把初始排列变成目标排列。
        order = list(plan.initial_order)
        for step in plan.steps:
            self.assertEqual(tuple(order), step.order_before)
            order[step.index], order[step.index + 1] = order[step.index + 1], order[step.index]
            self.assertEqual(tuple(order), step.order_after)
        self.assertTrue(equivalent(self.bdd, plan.target_bdd))
        # 全赋值再独立核对一次。
        for assignment in all_assignments(self.bdd.variables):
            for name, root in self.bdd.roots.items():
                self.assertEqual(
                    self.bdd.evaluate(root, assignment),
                    plan.target_bdd.evaluate(plan.target_bdd.roots[name], assignment),
                )

    def test_peak_accounting_identity_and_pinned_old_roots(self):
        plan = plan_reorder(self.bdd, ("c", "a", "d", "b"))
        old_reach = self.factory.reachable(list(self.bdd.roots.values()))

        previous_reach = old_reach
        running_order = list(plan.initial_order)
        simulated_peak = plan.initial_resident
        for step in plan.steps:
            running_order[step.index], running_order[step.index + 1] = (
                running_order[step.index + 1],
                running_order[step.index],
            )
            # 重放该状态，独立计算可达集合。
            state_bdd = self._replay(running_order)
            new_reach = self.factory.reachable(list(state_bdd.roots.values()))
            resident = old_reach | new_reach

            self.assertEqual(set(step.resident_node_ids), {n.node_id for n in resident})
            # 钉住语义：旧根持有的节点绝不能出现在中间回收集合里。
            old_ids = {n.node_id for n in old_reach}
            self.assertFalse(set(step.reclaimed_node_ids) & old_ids)
            # 回收集合恒等式：当前可达 - 新可达 - 旧可达。
            expected_reclaim = {n.node_id for n in (previous_reach - new_reach) - old_reach}
            self.assertEqual(set(step.reclaimed_node_ids), expected_reclaim)
            # 新建节点在当步仍常驻。
            self.assertTrue(set(step.created_node_ids).issubset(set(step.resident_node_ids)))
            simulated_peak = max(simulated_peak, len(resident))
            previous_reach = new_reach

        self.assertEqual(plan.peak_resident, simulated_peak)
        # 发布后只剩新根可达；旧批次独占节点在最后一步统一释放。
        target_reach = self.factory.reachable(list(plan.target_bdd.roots.values()))
        self.assertEqual(
            set(plan.final_released_node_ids),
            {n.node_id for n in old_reach - target_reach},
        )
        self.assertEqual(plan.final_resident, len(target_reach))
        self.assertEqual(
            plan.peak_resident,
            max(plan.initial_resident, max((s.resident_count for s in plan.steps), default=0)),
        )

    def _replay(self, order):
        bdd = self.bdd
        # 用冒泡方式把当前顺序换到目标，保证只使用相邻交换。
        current = list(bdd.variables)
        for target_pos, wanted in enumerate(order):
            at = current.index(wanted, target_pos)
            while at > target_pos:
                bdd, _ = adjacent_swap(bdd, at - 1)
                current[at - 1], current[at] = current[at], current[at - 1]
                at -= 1
        return bdd

    def test_brute_force_plan_minimizes_peak(self):
        """枚举排列图上全部简单路径，独立确认规划器的峰值最优。"""
        target = ("d", "a", "c", "b")
        plan = plan_reorder(self.bdd, target)
        best_peak = self._brute_force_peak(target)
        self.assertEqual(plan.peak_resident, best_peak)

    def _brute_force_peak(self, target):
        start = tuple(self.bdd.variables)
        old_reach = self.factory.reachable(list(self.bdd.roots.values()))
        best = [len(old_reach)]

        def walk(order, bdd, peak, visited):
            if peak > best[0]:
                return  # 不可能更优，剪枝
            if order == target:
                best[0] = min(best[0], peak)
                return
            for i in range(len(order) - 1):
                nxt = list(order)
                nxt[i], nxt[i + 1] = nxt[i + 1], nxt[i]
                nxt = tuple(nxt)
                if nxt in visited:
                    continue  # 只枚举简单路径，避免无限游走
                new_bdd, _ = adjacent_swap(bdd, i)
                new_reach = self.factory.reachable(list(new_bdd.roots.values()))
                walk(
                    nxt,
                    new_bdd,
                    max(peak, len(old_reach | new_reach)),
                    visited | {nxt},
                )

        walk(start, self.bdd, len(old_reach), {start})
        return best[0]

    def test_capacity_feasibility(self):
        target = ("d", "c", "b", "a")
        plan = plan_reorder(self.bdd, target)
        tight = plan_reorder(self.bdd, target, capacity=plan.peak_resident)
        self.assertTrue(tight.feasible)
        over = plan_reorder(self.bdd, target, capacity=plan.peak_resident - 1)
        self.assertFalse(over.feasible)
        # 容量约束不改变最优峰值本身。
        self.assertEqual(over.peak_resident, plan.peak_resident)
        with self.assertRaises(ValueError):
            plan_reorder(self.bdd, target, capacity=-1)

    def test_identical_order_is_zero_swaps(self):
        plan = plan_reorder(self.bdd, self.bdd.variables)
        self.assertEqual(plan.swap_count, 0)
        self.assertEqual(plan.steps, ())
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.peak_resident, plan.initial_resident)
        self.assertEqual(plan.final_released_node_ids, ())
        self.assertIs(plan.target_bdd, self.bdd)

    def test_common_subgraph_held_by_old_batch_not_released_early(self):
        """构造中途存在可回收节点、且公用节点被旧批次钉住的场景。"""
        factory = NodeFactory()
        bdd = build_bdd(
            ("a", "b", "c"),
            {"r1": "a & b | !a & c", "r2": "a & (b | c)"},
            factory=factory,
        )
        plan = plan_reorder(bdd, ("c", "b", "a"))
        old_ids = {n.node_id for n in factory.reachable(list(bdd.roots.values()))}
        for step in plan.steps:
            self.assertFalse(set(step.reclaimed_node_ids) & old_ids)
        # 至少出现过一次中间回收，证明记账真的在发生。
        self.assertTrue(any(step.reclaimed_node_ids for step in plan.steps))
        # 被旧批次占用的公用节点最终也不出现在释放集里（新根仍持有）。
        target_ids = {n.node_id for n in factory.reachable(list(plan.target_bdd.roots.values()))}
        self.assertFalse(set(plan.final_released_node_ids) & target_ids)
        self.assertTrue(equivalent(bdd, plan.target_bdd))

    def test_seven_variable_reverse_order(self):
        variables = tuple("abcdefg")
        factory = NodeFactory()
        bdd = build_bdd(
            variables,
            {
                "r1": "a & b | c & d | e & f | g",
                "r2": "(a <-> b) & (c | d) & !(e & f & g)",
                "r3": "a -> b -> c -> d -> e -> f -> g",
            },
            factory=factory,
        )
        plan = plan_reorder(bdd, tuple(reversed(variables)))
        self.assertEqual(plan.swap_count, 7 * 6 // 2)
        self.assertLessEqual(plan.states_explored, 7 * 6 * 5 * 4 * 3 * 2)
        self.assertTrue(equivalent(bdd, plan.target_bdd))
        # 每一步的常驻集合都不低于当时任一单图的可达集合。
        old_reach = factory.reachable(list(bdd.roots.values()))
        for step in plan.steps:
            self.assertGreaterEqual(step.resident_count, len(old_reach))
        tight = plan_reorder(bdd, tuple(reversed(variables)), capacity=plan.peak_resident)
        self.assertTrue(tight.feasible)

    def test_invalid_target_order_rejected(self):
        with self.assertRaises(ValueError):
            plan_reorder(self.bdd, ("a", "b", "c"))          # 缺少 d
        with self.assertRaises(ValueError):
            plan_reorder(self.bdd, ("a", "b", "c", "c"))     # 重复
        with self.assertRaises(ValueError):
            plan_reorder(self.bdd, ("a", "b", "c", "x"))     # 陌生变量


if __name__ == "__main__":
    unittest.main()
