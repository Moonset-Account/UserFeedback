"""规划器核心规则测试：释放判定、共享页、锁页、保留约束与并列定序。"""

import unittest

from memory_reclaim import (
    ConfirmOutcome,
    ConfirmedGenerationError,
    InfeasibleTargetError,
    InvalidTreeError,
    Node,
    PageMapping,
    Process,
    ReclaimError,
    ReclaimPlanner,
)


def leaf(node_id, pids_and_pages, *, abort_cost=None, min_active_leaves=0):
    """快速构造叶子：pids_and_pages 为 {pid: [page_id, ...]}。"""
    processes = [
        Process(pid=pid, mappings=tuple(PageMapping(page_id=pid_) for pid_ in pages))
        for pid, pages in pids_and_pages.items()
    ]
    return Node(
        node_id,
        processes=processes,
        abort_cost=abort_cost,
        min_active_leaves=min_active_leaves,
    )


def basic_tree():
    """root(1) -> g(2)[l3, l4], g(5)[l6, l7]；四个叶各持一个独占页。"""
    g2 = Node(
        2,
        children=[
            leaf(3, {"p3": [30]}, abort_cost=3),
            leaf(4, {"p4": [40]}, abort_cost=4),
        ],
        abort_cost=10,
    )
    g5 = Node(
        5,
        children=[
            leaf(6, {"p6": [60]}, abort_cost=6),
            leaf(7, {"p7": [70]}, abort_cost=7),
        ],
        abort_cost=20,
    )
    root = Node(1, children=[g2, g5])
    return ReclaimPlanner(root)


class TestBasicReclaim(unittest.TestCase):
    def test_cheapest_single_leaf_meets_target_of_one(self):
        planner = basic_tree()
        plan = planner.plan(1)
        self.assertEqual(plan.selected_node_ids, (3,))
        self.assertEqual(plan.freed_page_ids, (30,))
        self.assertEqual(plan.freed_count, 1)
        self.assertEqual(plan.business_loss, 3.0)
        self.assertTrue(plan.meets_target)

    def test_target_two_picks_two_cheapest_leaves(self):
        planner = basic_tree()
        plan = planner.plan(2)
        self.assertEqual(plan.selected_node_ids, (3, 4))
        self.assertEqual(plan.business_loss, 7.0)
        self.assertEqual(plan.freed_count, 2)
        self.assertEqual(set(plan.freed_page_ids), {30, 40})

    def test_remaining_leaves_per_node_and_per_level(self):
        planner = basic_tree()
        plan = planner.plan(2)  # 杀掉叶 3、4，g2 子树全灭
        by_node = plan.remaining_leaves_by_node
        self.assertEqual(by_node[1], 2)  # 根：剩叶 6、7
        self.assertEqual(by_node[2], 0)
        self.assertEqual(by_node[3], 0)
        self.assertEqual(by_node[4], 0)
        self.assertEqual(by_node[5], 2)
        self.assertEqual(by_node[6], 1)
        self.assertEqual(by_node[7], 1)
        # level 0=root, 1=g2/g5, 2=四个叶
        self.assertEqual(plan.remaining_leaves_by_level, {0: 2, 1: 2, 2: 2})
        self.assertEqual(plan.active_leaf_count, 2)
        self.assertEqual(plan.total_leaves, 4)

    def test_group_node_kills_whole_subtree(self):
        planner = basic_tree()
        # 目标 2：杀 g2(损失10) 可一次释放两页；但 3+4 只要 7，故仍选叶组合。
        plan = planner.plan(2)
        self.assertEqual(plan.selected_node_ids, (3, 4))
        # 目标 3 时，g2(10)+叶6(6)=16 对比 3+4+6=13，叶子组合更便宜。
        plan3 = planner.plan(3)
        self.assertEqual(plan3.selected_node_ids, (3, 4, 6))
        self.assertEqual(plan3.business_loss, 13.0)
        self.assertEqual(plan3.freed_count, 3)

    def test_group_node_wins_when_cheaper(self):
        # 把叶 3、4 的损失抬高，使 g2 整组终止更划算。
        g2 = Node(
            2,
            children=[
                leaf(3, {"p3": [30]}, abort_cost=100),
                leaf(4, {"p4": [40]}, abort_cost=100),
            ],
            abort_cost=5,
        )
        g5 = Node(
            5,
            children=[
                leaf(6, {"p6": [60]}, abort_cost=6),
                leaf(7, {"p7": [70]}, abort_cost=7),
            ]
        )
        planner = ReclaimPlanner(Node(1, children=[g2, g5]))
        plan = planner.plan(2)
        self.assertEqual(plan.selected_node_ids, (2,))
        self.assertEqual(set(plan.freed_page_ids), {30, 40})
        self.assertEqual(plan.business_loss, 5.0)
        # 子孙随父终止，剩余叶统计正确。
        self.assertEqual(plan.remaining_leaves_by_node[2], 0)
        self.assertEqual(plan.active_leaf_count, 2)


class TestSharedAndLockedPages(unittest.TestCase):
    def test_shared_page_released_only_when_all_holders_killed(self):
        # 页 99 同时映射在叶 3 与叶 6 的进程上。
        g2 = Node(
            2,
            children=[
                Node(
                    3,
                    processes=[
                        Process(
                            "p3",
                            (PageMapping(30), PageMapping(99)),
                        )
                    ],
                    abort_cost=3,
                ),
                leaf(4, {"p4": [40]}, abort_cost=4),
            ]
        )
        g5 = Node(
            5,
            children=[
                Node(
                    6,
                    processes=[Process("p6", (PageMapping(60), PageMapping(99)))],
                    abort_cost=6,
                ),
                leaf(7, {"p7": [70]}, abort_cost=7),
            ]
        )
        planner = ReclaimPlanner(Node(1, children=[g2, g5]))

        # 只杀叶 3：页 99 仍被叶 6 持有，不释放；只释放页 30。
        plan1 = planner.plan(1)
        self.assertEqual(plan1.selected_node_ids, (3,))
        self.assertEqual(plan1.freed_page_ids, (30,))

        # 目标 2 必须同时杀 3 和 6 才能拿到共享页 99，或杀两个独占页持有者。
        # 3+6 损失 9 释放 {30, 60, 99} 共 3 页；3+4 损失 7 释放 {30, 40} 两页。
        plan2 = planner.plan(2)
        self.assertEqual(plan2.selected_node_ids, (3, 4))
        self.assertEqual(set(plan2.freed_page_ids), {30, 40})

        # 目标 3：3+6 即可（30/60/99），损失 9。
        plan3 = planner.plan(3)
        self.assertEqual(plan3.selected_node_ids, (3, 6))
        self.assertEqual(set(plan3.freed_page_ids), {30, 60, 99})
        self.assertEqual(plan3.freed_count, 3)

    def test_same_page_mapped_by_two_processes_on_one_leaf_counts_once(self):
        # 同一叶子上两个进程映射同一页；该页只算一个物理页。
        node = Node(
            3,
            processes=[
                Process("p3a", (PageMapping(99),)),
                Process("p3b", (PageMapping(99), PageMapping(31))),
            ],
            abort_cost=3,
        )
        planner = ReclaimPlanner(Node(1, children=[node]))
        plan = planner.plan(1)
        self.assertEqual(plan.freed_count, 2)  # 页 99 与 31，不重复计数
        self.assertEqual(set(plan.freed_page_ids), {99, 31})

    def test_locked_page_never_released_even_if_all_holders_killed(self):
        node = Node(
            3,
            processes=[
                Process(
                    "p3",
                    (PageMapping(30, locked=True), PageMapping(31)),
                )
            ],
            abort_cost=3,
        )
        planner = ReclaimPlanner(Node(1, children=[node]))
        plan = planner.plan(1)
        self.assertEqual(plan.freed_page_ids, (31,))
        self.assertNotIn(30, plan.freed_page_ids)
        # 锁页仍驻留：把目标设为 2 时不可行。
        with self.assertRaises(InfeasibleTargetError) as ctx:
            planner.plan(2)
        self.assertEqual(ctx.exception.max_freeable, 1)

    def test_external_holder_makes_page_unfreeable(self):
        node = Node(
            3,
            processes=[Process("p3", (PageMapping(30), PageMapping(31)))],
            abort_cost=3,
        )
        planner = ReclaimPlanner(
            Node(1, children=[node]), external_holders={30: "other-cgroup"}
        )
        plan = planner.plan(1)
        self.assertEqual(plan.freed_page_ids, (31,))
        with self.assertRaises(InfeasibleTargetError):
            planner.plan(2)


class TestActiveLeafConstraints(unittest.TestCase):
    def test_min_active_leaves_blocks_over_reclaim(self):
        g2 = Node(
            2,
            children=[
                leaf(3, {"p3": [30]}, abort_cost=3),
                leaf(4, {"p4": [40]}, abort_cost=4),
            ],
            min_active_leaves=1,  # g2 内至少留一个叶
        )
        g5 = Node(
            5,
            children=[
                leaf(6, {"p6": [60]}, abort_cost=6),
                leaf(7, {"p7": [70]}, abort_cost=7),
            ]
        )
        planner = ReclaimPlanner(Node(1, children=[g2, g5]))
        # 目标 2：不能同时杀 3、4；最便宜的合法组合是 3+6（损失 9）。
        plan = planner.plan(2)
        self.assertEqual(set(plan.selected_node_ids), {3, 6})
        self.assertEqual(plan.remaining_leaves_by_node[2], 1)

    def test_constraint_on_root(self):
        root = Node(
            1,
            children=[
                leaf(3, {"p3": [30]}, abort_cost=3),
                leaf(4, {"p4": [40]}, abort_cost=4),
            ],
            min_active_leaves=1,
        )
        planner = ReclaimPlanner(root)
        plan = planner.plan(1)
        self.assertEqual(plan.selected_node_ids, (3,))
        with self.assertRaises(InfeasibleTargetError):
            planner.plan(2)  # 根要求至少留一个叶，最多杀一个

    def test_selectable_node_violating_own_constraint_is_skipped(self):
        g2 = Node(
            2,
            children=[
                leaf(3, {"p3": [30]}, abort_cost=3),
                leaf(4, {"p4": [40]}, abort_cost=4),
            ],
            abort_cost=5,
            min_active_leaves=1,
        )
        planner = ReclaimPlanner(Node(1, children=[g2]))
        # 杀 g2 会让其活跃叶变 0，违反自身约束；只能单杀叶 3。
        plan = planner.plan(1)
        self.assertEqual(plan.selected_node_ids, (3,))
        with self.assertRaises(InfeasibleTargetError):
            planner.plan(2)

    def test_zero_target_returns_empty_plan(self):
        planner = basic_tree()
        plan = planner.plan(0)
        self.assertEqual(plan.selected_node_ids, ())
        self.assertEqual(plan.freed_count, 0)
        self.assertEqual(plan.business_loss, 0.0)
        self.assertEqual(plan.active_leaf_count, 4)
        self.assertTrue(plan.meets_target)


class TestTieBreaking(unittest.TestCase):
    def test_equal_loss_prefers_more_active_leaves(self):
        # 叶 3 独占两页，叶 4、6 各独占一页；三者损失都为 3。
        g2 = Node(
            2,
            children=[
                leaf(3, {"p3": [30, 31]}, abort_cost=3),
                leaf(4, {"p4": [40]}, abort_cost=3),
            ]
        )
        g5 = Node(5, children=[leaf(6, {"p6": [60]}, abort_cost=3)])
        planner = ReclaimPlanner(Node(1, children=[g2, g5]))
        # 目标 2：杀叶3（杀1个叶，留2个活跃叶）对比 杀4+6（杀2个叶，留1个）。
        plan = planner.plan(2)
        self.assertEqual(plan.selected_node_ids, (3,))
        self.assertEqual(plan.active_leaf_count, 2)
        self.assertEqual(plan.business_loss, 3.0)

    def test_equal_loss_and_leaves_orders_by_node_id(self):
        # 叶 3 与叶 4 各持一页、同损失；目标 1 时选节点号更小的 3。
        g2 = Node(
            2,
            children=[
                leaf(3, {"p3": [30]}, abort_cost=5),
                leaf(4, {"p4": [40]}, abort_cost=5),
            ]
        )
        planner = ReclaimPlanner(Node(1, children=[g2]))
        plan = planner.plan(1)
        self.assertEqual(plan.selected_node_ids, (3,))

    def test_lexicographic_order_on_multi_node_ties(self):
        # 两个组合同损失、同样杀两个叶：{3,7} 与 {4,6}，前者节点号序列字典序更小。
        g2 = Node(
            2,
            children=[
                leaf(3, {"p3": [30]}, abort_cost=1),
                leaf(4, {"p4": [40]}, abort_cost=2),
            ]
        )
        g5 = Node(
            5,
            children=[
                leaf(6, {"p6": [60]}, abort_cost=2),
                leaf(7, {"p7": [70]}, abort_cost=1),
            ]
        )
        planner = ReclaimPlanner(Node(1, children=[g2, g5]))
        plan = planner.plan(2)  # 损失均为 3：{3,7} 字典序小于 {4,6}
        self.assertEqual(plan.selected_node_ids, (3, 7))


class TestExhaustiveEnumeration(unittest.TestCase):
    def test_all_eighteen_selectables_are_enumerated(self):
        # 18 个可中止叶子，各持一个独占页、损失各异。
        leaves = [
            leaf(i, {f"p{i}": [1000 + i]}, abort_cost=i) for i in range(1, 19)
        ]
        planner = ReclaimPlanner(Node(0, children=leaves))
        self.assertEqual(len(planner.selectables), 18)
        plan = planner.plan(10)
        # 最便宜的 10 个叶子：节点 1..10（损失 1..10）。
        self.assertEqual(plan.selected_node_ids, tuple(range(1, 11)))
        self.assertEqual(plan.freed_count, 10)
        self.assertEqual(plan.business_loss, float(sum(range(1, 11))))
        self.assertEqual(plan.active_leaf_count, 8)
        # 全杀可释放 18 页。
        full = planner.plan(18)
        self.assertEqual(len(full.selected_node_ids), 18)
        self.assertEqual(full.freed_count, 18)
        self.assertEqual(full.active_leaf_count, 0)

    def test_more_than_eighteen_selectables_rejected(self):
        leaves = [
            leaf(i, {f"p{i}": [i]}, abort_cost=1) for i in range(1, 20)
        ]
        with self.assertRaises(InvalidTreeError):
            ReclaimPlanner(Node(0, children=leaves))


class TestEvaluateAndValidation(unittest.TestCase):
    def test_evaluate_explicit_selection(self):
        planner = basic_tree()
        result = planner.evaluate([4, 6], target_pages=2)
        self.assertEqual(result.selected_node_ids, (4, 6))
        self.assertEqual(set(result.freed_page_ids), {40, 60})
        self.assertEqual(result.business_loss, 10.0)
        self.assertEqual(result.active_leaf_count, 2)

    def test_evaluate_rejects_constraint_violation(self):
        g2 = Node(
            2,
            children=[
                leaf(3, {"p3": [30]}, abort_cost=3),
                leaf(4, {"p4": [40]}, abort_cost=4),
            ],
            min_active_leaves=1,
        )
        planner = ReclaimPlanner(Node(1, children=[g2]))
        with self.assertRaises(ReclaimError):
            planner.evaluate([3, 4])

    def test_evaluate_rejects_unknown_node(self):
        planner = basic_tree()
        with self.assertRaises(InvalidTreeError):
            planner.evaluate([999])

    def test_invalid_inputs(self):
        with self.assertRaises(InvalidTreeError):
            Node(1, processes=[Process("p", (PageMapping(1, generation=-1),))])
        with self.assertRaises(InvalidTreeError):
            Node(
                1,
                children=[Node(2)],
                processes=[Process("p", (PageMapping(1),))],
            )  # 非叶子驻留进程
        with self.assertRaises(InvalidTreeError):
            Node(1, min_active_leaves=2, children=[Node(2)])  # 约束超过叶数
        planner = ReclaimPlanner(Node(1, children=[Node(2)]))
        with self.assertRaises(InvalidTreeError):
            planner.plan(-1)
        # 重复节点号。
        with self.assertRaises(InvalidTreeError):
            ReclaimPlanner(
                Node(1, children=[Node(2, abort_cost=1), Node(2, abort_cost=1)])
            )


if __name__ == "__main__":
    unittest.main()
