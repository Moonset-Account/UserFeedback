"""边界条件、输入静态校验与方向语义。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from isolation_acceptance import PlanError, parse_plan, verify_plan
from isolation_acceptance.reachability import evaluate_constraints, is_reachable

from helpers import batch, make_plan, step


class BoundaryAndValidationTests(unittest.TestCase):
    def test_initial_state_violation_is_zero_length_anomaly(self):
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[("iso-a-b", "forbid", "A", "B")],
            batches=[batch("b1", [step("s1", "disable", "A", "B")])],
        )
        result = verify_plan(parse_plan(data))
        self.assertEqual(result.status, "anomaly")
        self.assertEqual(result.anomaly.scenario, "initial")
        self.assertEqual(result.anomaly.sequence, ())
        self.assertEqual([c.cid for c in result.anomaly.violations], ["iso-a-b"])

    def test_directed_reachability_respects_edge_direction(self):
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[
                ("allow-a-b", "allow", "A", "B"),
                ("iso-b-a", "forbid", "B", "A"),
            ],
            batches=[],
        )
        result = verify_plan(parse_plan(data))
        self.assertEqual(result.status, "satisfied")

    def test_empty_change_order_is_satisfied(self):
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[("allow-a-b", "allow", "A", "B")],
            batches=[],
        )
        result = verify_plan(parse_plan(data))
        self.assertEqual(result.status, "satisfied")
        self.assertEqual(result.plan_step_count, 0)
        # 没有步骤时只有 success 一个场景。
        self.assertEqual([s.scenario for s in result.scenarios], ["success"])

    def test_self_zone_is_always_reachable(self):
        data = make_plan(
            zones=["A"],
            edges=[],
            constraints=[("allow-a-a", "allow", "A", "A")],
            batches=[],
        )
        self.assertEqual(verify_plan(parse_plan(data)).status, "satisfied")

    def test_unknown_zone_in_edge_rejected(self):
        data = make_plan(
            zones=["A"],
            edges=[("A", "Z")],
            constraints=[],
            batches=[],
        )
        with self.assertRaises(PlanError):
            parse_plan(data)

    def test_duplicate_step_id_rejected(self):
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[],
            batches=[
                batch("b1", [step("s1", "disable", "A", "B")]),
                batch("b2", [step("s1", "enable", "A", "B")]),
            ],
        )
        with self.assertRaises(PlanError):
            parse_plan(data)

    def test_duplicate_edge_touch_rejected(self):
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[],
            batches=[
                batch(
                    "b1",
                    [
                        step("s1", "disable", "A", "B"),
                        step("s2", "enable", "A", "B"),
                    ],
                )
            ],
        )
        with self.assertRaises(PlanError):
            parse_plan(data)

    def test_unknown_receipt_reference_rejected(self):
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[],
            batches=[batch("b1", [step("s1", "disable", "A", "B", requires=["ghost"])])],
        )
        with self.assertRaises(PlanError):
            parse_plan(data)

    def test_dependency_cycle_rejected(self):
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[],
            batches=[
                batch(
                    "b1",
                    [
                        step("s1", "enable", "B", "A", requires=["s2"]),
                        step("s2", "disable", "A", "B", requires=["s1"]),
                    ],
                )
            ],
        )
        with self.assertRaises(PlanError):
            parse_plan(data)

    def test_disconnected_initial_graph_rejected(self):
        data = make_plan(
            zones=["A", "B", "C"],
            edges=[("A", "B")],
            constraints=[],
            batches=[],
        )
        with self.assertRaises(PlanError):
            parse_plan(data)

    def test_rollback_reference_unknown_rejected(self):
        data = make_plan(
            zones=["A", "B"],
            edges=[("A", "B")],
            constraints=[],
            batches=[
                batch("b1", [step("s1", "disable", "A", "B", rollback=["ghost"])])
            ],
        )
        with self.assertRaises(PlanError):
            parse_plan(data)

    def test_reachability_helper_smoke(self):
        edges = frozenset({("A", "B"), ("B", "C")})
        self.assertTrue(is_reachable(edges, "A", "C"))
        self.assertFalse(is_reachable(edges, "C", "A"))
        plan = parse_plan(
            make_plan(
                zones=["A", "B", "C"],
                edges=list(edges),
                constraints=[("iso-c-a", "forbid", "C", "A")],
                batches=[],
            )
        )
        self.assertEqual(evaluate_constraints(plan.initial_edges, plan.constraints), [])


if __name__ == "__main__":
    unittest.main()
