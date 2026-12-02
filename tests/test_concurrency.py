"""并发世代号、共享页转移与执行前重算的测试。"""

import unittest

from memory_reclaim import (
    ConfirmOutcome,
    ConfirmedGenerationError,
    InfeasibleTargetError,
    ReclaimPlanner,
)


def tree_spec(pages_by_leaf, *, generations=None, locked=(), costs=None):
    """构造两叶树规格：pages_by_leaf = {3: [30], 6: [30, 60]}。"""
    generations = generations or {}
    children = []
    for leaf_id, pages in pages_by_leaf.items():
        mappings = [
            {
                "page_id": page,
                "generation": generations.get(page, 1),
                "locked": page in locked,
            }
            for page in pages
        ]
        children.append(
            {
                "node_id": leaf_id,
                "abort_cost": (costs or {}).get(leaf_id, leaf_id),
                "processes": [{"pid": f"p{leaf_id}", "mappings": mappings}],
            }
        )
    return {"node_id": 1, "children": children}


class TestGenerationAndConfirmation(unittest.TestCase):
    def test_snapshot_generation_is_max_mapping_generation(self):
        spec = tree_spec({3: [30], 6: [60, 61]}, generations={30: 2, 60: 5, 61: 3})
        planner = ReclaimPlanner.from_spec(spec)
        self.assertEqual(planner.snapshot_generation, 5)
        plan = planner.plan(1)
        self.assertEqual(plan.snapshot_generation, 5)

    def test_unchanged_state_confirms_original_plan(self):
        spec = tree_spec({3: [30], 6: [60]})
        planner = ReclaimPlanner.from_spec(spec)
        plan = planner.plan(1)
        self.assertEqual(plan.selected_node_ids, (3,))

        result = planner.confirm(
            spec, target_pages=1, observed_generation=1
        )
        self.assertEqual(result.outcome, ConfirmOutcome.CONFIRMED)
        self.assertIsNotNone(result.plan)
        self.assertEqual(result.plan.selected_node_ids, (3,))
        self.assertEqual(result.changed_page_ids, ())

    def test_shared_page_moved_to_other_group_triggers_recalculation(self):
        # 页 99 初始由叶 3、6 共享；杀 {3,6} 可释放 30/60/99 三页。
        spec = tree_spec({3: [30, 99], 6: [60, 99]})
        planner = ReclaimPlanner.from_spec(spec)
        plan = planner.plan(3)
        self.assertEqual(set(plan.selected_node_ids), {3, 6})
        self.assertIn(99, plan.freed_page_ids)

        # 执行前，页 99 已转给别的组（树外持有者），原方案只能释放两页。
        result = planner.confirm(
            spec,
            target_pages=3,
            observed_generation=2,
            latest_external_holders={99: "sibling-cgroup"},
        )
        self.assertEqual(result.outcome, ConfirmOutcome.INFEASIBLE_AFTER_RECALCULATION)
        self.assertIsNone(result.plan)
        self.assertEqual(result.max_freeable_after_recalc, 2)
        self.assertIn(99, result.changed_page_ids)

    def test_recalculation_finds_new_feasible_plan(self):
        # 三个叶：3、6、7；页 99 由 3、6 共享。
        spec = {
            "node_id": 1,
            "children": [
                {
                    "node_id": 3,
                    "abort_cost": 3,
                    "processes": [
                        {"pid": "p3", "mappings": [
                            {"page_id": 30, "generation": 1},
                            {"page_id": 99, "generation": 1},
                        ]}
                    ],
                },
                {
                    "node_id": 6,
                    "abort_cost": 6,
                    "processes": [
                        {"pid": "p6", "mappings": [
                            {"page_id": 60, "generation": 1},
                            {"page_id": 99, "generation": 1},
                        ]}
                    ],
                },
                {
                    "node_id": 7,
                    "abort_cost": 7,
                    "processes": [
                        {"pid": "p7", "mappings": [
                            {"page_id": 70, "generation": 1}
                        ]}
                    ],
                },
            ],
        }
        planner = ReclaimPlanner.from_spec(spec)
        plan = planner.plan(3)  # 杀 3+6 释放 30/60/99，损失 9
        self.assertEqual(set(plan.freed_page_ids), {30, 60, 99})

        # 页 99 转出后，重算：杀 3+6+7 释放 30/60/70 仍可达标。
        result = planner.confirm(
            spec,
            target_pages=3,
            observed_generation=4,
            latest_external_holders={99: "sibling-cgroup"},
        )
        self.assertEqual(result.outcome, ConfirmOutcome.RECALCULATED)
        self.assertIsNotNone(result.plan)
        self.assertEqual(set(result.plan.selected_node_ids), {3, 6, 7})
        self.assertEqual(set(result.plan.freed_page_ids), {30, 60, 70})
        self.assertEqual(result.plan.freed_count, 3)
        self.assertEqual(result.observed_generation, 4)

    def test_generation_advance_without_page_change_still_recalculates(self):
        # 映射世代推进但页集合未变：按题面“重算后才能确认”，走重算路径。
        spec_v1 = tree_spec({3: [30], 6: [60]}, generations={30: 1, 60: 1})
        planner = ReclaimPlanner.from_spec(spec_v1)
        planner.plan(1)

        spec_v2 = tree_spec({3: [30], 6: [60]}, generations={30: 2, 60: 2})
        result = planner.confirm(
            spec_v2, target_pages=1, observed_generation=2
        )
        self.assertEqual(result.outcome, ConfirmOutcome.RECALCULATED)
        self.assertIsNotNone(result.plan)
        self.assertEqual(result.plan.selected_node_ids, (3,))

    def test_stale_observed_generation_is_rejected(self):
        spec = tree_spec({3: [30], 6: [60]}, generations={30: 5, 60: 5})
        planner = ReclaimPlanner.from_spec(spec)
        planner.plan(1)
        with self.assertRaises(ConfirmedGenerationError):
            planner.confirm(spec, target_pages=1, observed_generation=3)

    def test_mapping_change_adds_holder_inside_tree(self):
        # 世代推进后，叶 6 新映射了原本只被叶 3 持有的页 30（共享页转移的一种）。
        spec_v1 = tree_spec({3: [30], 6: [60]}, generations={30: 1, 60: 1})
        planner = ReclaimPlanner.from_spec(spec_v1)
        plan_v1 = planner.plan(2)  # 杀 3、6，释放 30、60
        self.assertEqual(plan_v1.freed_count, 2)

        spec_v2 = tree_spec(
            {3: [30], 6: [60, 30]},
            generations={30: 2, 60: 1},
        )
        # 原方案杀 {3,6} 后，页 30 的新持有者也被杀，仍能释放，但世代已推进。
        result = planner.confirm(
            spec_v2, target_pages=2, observed_generation=2
        )
        self.assertEqual(result.outcome, ConfirmOutcome.RECALCULATED)
        self.assertIsNotNone(result.plan)
        self.assertEqual(result.plan.freed_count, 2)

        # 若新持有者在未被原方案覆盖的叶 7 上，原方案释放量下降。
        spec_with_leaf7 = {
            "node_id": 1,
            "children": [
                {
                    "node_id": 3,
                    "abort_cost": 3,
                    "processes": [{"pid": "p3", "mappings": [
                        {"page_id": 30, "generation": 1}
                    ]}],
                },
                {
                    "node_id": 6,
                    "abort_cost": 6,
                    "processes": [{"pid": "p6", "mappings": [
                        {"page_id": 60, "generation": 1}
                    ]}],
                },
                {  # 叶 7 初始只持有自己的页，世代推进后又持有页 30
                    "node_id": 7,
                    "abort_cost": 7,
                    "processes": [{"pid": "p7", "mappings": [
                        {"page_id": 70, "generation": 1}
                    ]}],
                },
            ],
        }
        spec_v3 = {
            "node_id": 1,
            "children": [
                {
                    "node_id": 3,
                    "abort_cost": 3,
                    "processes": [{"pid": "p3", "mappings": [
                        {"page_id": 30, "generation": 2}
                    ]}],
                },
                {
                    "node_id": 6,
                    "abort_cost": 6,
                    "processes": [{"pid": "p6", "mappings": [
                        {"page_id": 60, "generation": 1}
                    ]}],
                },
                {
                    "node_id": 7,
                    "abort_cost": 7,
                    "processes": [{"pid": "p7", "mappings": [
                        {"page_id": 30, "generation": 2}
                    ]}],
                },
            ],
        }
        planner2 = ReclaimPlanner.from_spec(spec_with_leaf7)
        planner2.plan(2)
        result2 = planner2.confirm(
            spec_v3, target_pages=2, observed_generation=2
        )
        # 重算后方案必须包含叶 7 才能释放页 30。
        self.assertEqual(result2.outcome, ConfirmOutcome.RECALCULATED)
        self.assertIsNotNone(result2.plan)
        self.assertIn(7, result2.plan.selected_node_ids)
        self.assertIn(30, result2.plan.freed_page_ids)

    def test_confirm_without_plan_is_an_error(self):
        spec = tree_spec({3: [30]})
        planner = ReclaimPlanner.from_spec(spec)
        with self.assertRaises(Exception):
            planner.confirm(spec, target_pages=1, observed_generation=1)

    def test_structure_change_between_snapshots_rejected(self):
        spec = tree_spec({3: [30], 6: [60]})
        planner = ReclaimPlanner.from_spec(spec)
        planner.plan(1)
        changed = {
            "node_id": 1,
            "children": [
                {
                    "node_id": 3,
                    "abort_cost": 3,
                    "processes": [{"pid": "p3", "mappings": [
                        {"page_id": 30, "generation": 2}
                    ]}],
                },
                {  # 叶 6 被新叶 8 替换
                    "node_id": 8,
                    "abort_cost": 8,
                    "processes": [{"pid": "p8", "mappings": [
                        {"page_id": 80, "generation": 2}
                    ]}],
                },
            ],
        }
        from memory_reclaim import InvalidTreeError

        with self.assertRaises(InvalidTreeError):
            planner.confirm(changed, target_pages=1, observed_generation=2)


if __name__ == "__main__":
    unittest.main()
