import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dr_diag.examples import build_cheapest_trap
from dr_diag.model import Check, Result, make_problem
from dr_diag.planner import plan
from dr_diag.replay import list_branches


class DeterminismTest(unittest.TestCase):
    def test_repeated_plans_are_identical(self):
        problem = build_cheapest_trap()
        first = plan(problem).to_dict()
        second = plan(problem).to_dict()
        self.assertEqual(first, second)

    def test_scenario_insertion_order_does_not_change_cost(self):
        checks = [
            Check("a", 2, parallel_with=frozenset({"b"})),
            Check("b", 3, parallel_with=frozenset({"a"})),
        ]
        table = {
            "s1": {"a": "ok", "b": "ok"},
            "s2": {"a": "bad", "b": "ok"},
            "s3": {"a": "bad", "b": "unknown"},
        }
        order_a = make_problem(["s1", "s2", "s3"], checks, table)
        order_b = make_problem(["s3", "s1", "s2"], checks, table)
        self.assertAlmostEqual(
            plan(order_a).worst_remaining_cost,
            plan(order_b).worst_remaining_cost,
        )


class TreeInvariantTest(unittest.TestCase):
    def test_candidate_sets_partition_parent(self):
        root = plan(build_cheapest_trap())

        def walk(node):
            if node.is_leaf:
                return
            union = set()
            for child in node.children.values():
                # 子候选是父候选的真子集，且彼此不相交。
                self.assertTrue(set(child.candidates).issubset(node.candidates))
                self.assertTrue(union.isdisjoint(child.candidates))
                union.update(child.candidates)
            self.assertEqual(union, set(node.candidates))
            for child in node.children.values():
                walk(child)

        walk(root)

    def test_no_duplicate_check_along_any_path(self):
        root = plan(build_cheapest_trap())
        for branch in list_branches(root):
            ids = [obs.check_id for obs in branch.observations]
            self.assertEqual(len(ids), len(set(ids)))

    def test_parallel_batch_respects_declared_relation(self):
        problem = make_problem(
            scenarios=["s1", "s2", "s3", "s4"],
            checks=[
                Check("a", 1, parallel_with=frozenset({"b"})),
                Check("b", 1, parallel_with=frozenset({"a"})),
                Check("c", 1),
            ],
            results={
                "s1": {"a": "ok", "b": "ok", "c": "ok"},
                "s2": {"a": "bad", "b": "ok", "c": "ok"},
                "s3": {"a": "bad", "b": "bad", "c": "ok"},
                "s4": {"a": "bad", "b": "bad", "c": "bad"},
            },
        )
        root = plan(problem)

        def walk(node):
            if node.is_leaf:
                return
            batch = node.step.batch
            if len(batch) > 1:
                for cid in batch:
                    others = set(batch) - {cid}
                    self.assertTrue(
                        others.issubset(problem.checks[cid].parallel_with)
                    )
            for child in node.children.values():
                walk(child)

        walk(root)

    def test_worst_cost_is_max_of_child_costs_plus_duration(self):
        root = plan(build_cheapest_trap())

        def walk(node):
            if node.is_leaf:
                self.assertEqual(node.worst_remaining_cost, 0)
                return
            expected = node.step.duration + max(
                child.worst_remaining_cost for child in node.children.values()
            )
            self.assertAlmostEqual(node.worst_remaining_cost, expected)
            for child in node.children.values():
                walk(child)

        walk(root)

    def test_branch_costs_never_exceed_worst_case(self):
        root = plan(build_cheapest_trap())
        for branch in list_branches(root):
            self.assertLessEqual(
                branch.cumulative_cost, root.worst_remaining_cost
            )
        # 至少存在一条分支达到最坏值。
        self.assertTrue(
            any(
                abs(b.cumulative_cost - root.worst_remaining_cost) < 1e-9
                for b in list_branches(root)
            )
        )


if __name__ == "__main__":
    unittest.main()
