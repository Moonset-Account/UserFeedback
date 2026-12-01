"""图规则: 公开分支单侧执行、私密选择双侧占材、多引用去重、同内容异实例。"""

import unittest

from prepmats.exceptions import GraphError, ReplayError, UnknownInstanceError
from prepmats.graph import Graph, Mul

from tests._builders import (
    make_workbench,
    private_select_graph,
    public_branch_graph,
    shared_ref_graph,
    simple_graph,
)


class TestGraphTraversal(unittest.TestCase):
    def test_simple_active_order(self):
        graph = simple_graph()
        ids = [m.instance_id for m in graph.active_instances()]
        self.assertEqual(ids, ["m1", "m2", "m3"])

    def test_shared_reference_counts_once(self):
        graph = shared_ref_graph()
        ids = [m.instance_id for m in graph.active_instances()]
        # m1 被 m2、m3 同时引用, 但只出现一次 -> 只消费一份材料。
        self.assertEqual(ids, ["m1", "m2", "m3"])
        self.assertEqual(len(ids), len(set(ids)))

        bench, _ = make_workbench(graph)
        plan = bench.reserve_plan()
        self.assertEqual(len(plan), 3)
        self.assertEqual(sorted(plan.values()), [1, 2, 3])

    def test_public_branch_only_selected_side_uses_material(self):
        graph = public_branch_graph(selected="left")
        ids = [m.instance_id for m in graph.active_instances()]
        self.assertIn("pub-left", ids)
        self.assertNotIn("pub-right", ids)
        bench, _ = make_workbench(graph)
        plan = bench.reserve_plan()
        self.assertEqual(set(plan), {"a", "pub-left", "tail"})
        # 剪枝侧实例不可操作。
        with self.assertRaises(UnknownInstanceError):
            bench.reserve("pub-right")

    def test_public_branch_switch_side(self):
        graph = public_branch_graph(selected="right")
        ids = [m.instance_id for m in graph.active_instances()]
        self.assertIn("pub-right", ids)
        self.assertNotIn("pub-left", ids)
        bench, _ = make_workbench(graph)
        plan = bench.reserve_plan()
        self.assertEqual(set(plan), {"a", "pub-right", "tail"})

    def test_private_select_both_sides_reserved(self):
        graph = private_select_graph()
        ids = [m.instance_id for m in graph.active_instances()]
        self.assertEqual(set(ids), {"a", "sel-left", "sel-right", "tail"})
        bench, _ = make_workbench(graph)
        plan = bench.reserve_plan()
        self.assertEqual(len(plan), 4)
        self.assertEqual(len(set(plan.values())), 4)

    def test_same_content_different_instances_get_different_materials(self):
        # 两个 Mul 操作数描述完全相同, 但实例编号不同。
        x = Mul("mul-A", operands=("x", "y"))
        y = Mul("mul-B", operands=("x", "y"))
        graph = Graph(roots=[y, x])
        bench, _ = make_workbench(graph)
        mid_a = bench.reserve("mul-A")
        mid_b = bench.reserve("mul-B")
        self.assertNotEqual(mid_a, mid_b)
        # 显式把 A 已占用的材料再绑给第三个实例必须被拒绝。
        with self.assertRaises(ReplayError):
            bench.allocator.bind("mul-C", mid_a)

    def test_duplicate_instance_id_rejected(self):
        a = Mul("dup")
        b = Mul("dup")
        graph = Graph(roots=[b, a])
        with self.assertRaises(GraphError):
            graph.active_instances()

    def test_cycle_rejected(self):
        a = Mul("a")
        b = Mul("b", preds=[a])
        a.preds.append(b)
        graph = Graph(roots=[b])
        with self.assertRaises(GraphError):
            graph.active_instances()


if __name__ == "__main__":
    unittest.main()
