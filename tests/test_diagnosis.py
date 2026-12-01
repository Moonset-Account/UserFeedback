"""Failure diagnosis: first exhausted constraint and honest reporting."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_precheck import precheck

import fixtures as fx


class TestPrecisionFailure(unittest.TestCase):
    def test_tight_tolerance_marks_precision_exhausted(self):
        res = precheck(fx.infeasible_precision_request())
        self.assertFalse(res.feasible)
        f = res.failure
        self.assertIsNotNone(f)
        self.assertEqual(f.reason, "precision_exceeded")
        self.assertEqual(f.first_exhausted, "precision")
        names = [c.name for c in f.checks]
        self.assertEqual(names, ["add_alignment", "output_level_floor", "precision"])
        prec = next(c for c in f.checks if c.name == "precision")
        self.assertFalse(prec.ok)
        self.assertTrue(prec.exhausted)
        # Best achievable bound is the unavoidable add error 0.03 (transforms
        # in this catalog only add rounding / preserve error).
        info = f.per_output["sum"]
        self.assertIsNotNone(info["best_error"])
        self.assertAlmostEqual(info["best_error"], 0.03, places=9)
        self.assertEqual(info["tolerance"], 0.001)
        self.assertLess(info["slack"], 0)
        # A best-effort plan is attached and itself structurally valid except
        # for the precision gate.
        self.assertIsNotNone(f.best_effort_plan)
        self.assertTrue(any("exceeds tolerance" in e for e in
                            f.best_effort_plan.validation_errors))

    def test_global_tolerance_mapping_via_number(self):
        req = fx.request(
            [fx.ct("a", 3, 10, 2.0, 0.01), fx.ct("b", 3, 10, 1.5, 0.02),
             fx.add("sum", "a", "b")],
            ["sum"], fx.rules(), tolerance=0.001,
        )
        res = precheck(req)
        self.assertFalse(res.feasible)
        self.assertEqual(res.failure.reason, "precision_exceeded")


class TestAlignmentFailure(unittest.TestCase):
    def test_missing_level_bridge_marks_alignment_first(self):
        res = precheck(fx.infeasible_alignment_request())
        self.assertFalse(res.feasible)
        f = res.failure
        self.assertEqual(f.reason, "alignment_unreachable")
        self.assertEqual(f.first_exhausted, "add_alignment")
        align = next(c for c in f.checks if c.name == "add_alignment")
        self.assertFalse(align.ok)
        self.assertTrue(align.exhausted)
        self.assertIn("aligned_add", align.detail)

    def test_scale_rule_absence_blocks_exponent_alignment(self):
        # Same level but exponents differ and no scale rule bridges them.
        req = fx.request(
            [fx.ct("x", 3, 10, 2.0, 0.0),
             fx.ct("z", 3, 12, 1.0, 0.0),
             fx.add("a", "x", "z")],
            ["a"], fx.rules(down=[fx.down("d32", 3, 2, 1.0)]),
            tolerance={"a": 1.0},
        )
        res = precheck(req)
        self.assertFalse(res.feasible)
        self.assertEqual(res.failure.reason, "alignment_unreachable")


class TestLevelFloorFailure(unittest.TestCase):
    def test_min_output_level_below_rule_chain(self):
        # Graph is computable, but output floor 5 cannot be met: highest level
        # in the graph is 3 and down rules only decrease.
        req = fx.shared_fork_request()
        req = fx.request(
            req.graph.nodes, list(req.graph.outputs), req.rules,
            tolerance={"branch_a": 0.05, "branch_b": 0.05},
            min_output_level=5,
        )
        res = precheck(req)
        self.assertFalse(res.feasible)
        # Alignment check passes; floor check is the first failure.
        self.assertEqual(res.failure.first_exhausted, "output_level_floor")
        self.assertEqual(res.failure.reason, "level_floor_exhausted")


class TestInvalidRequests(unittest.TestCase):
    def test_too_many_nodes(self):
        nodes = [fx.ct(f"i{i}", 1, 8, 1.0, 0.0) for i in range(11)]
        req = fx.request(nodes, ["i0"], fx.rules(), tolerance={"i0": 1.0})
        res = precheck(req)
        self.assertFalse(res.feasible)
        self.assertEqual(res.failure.reason, "invalid_request")
        self.assertTrue(any("limit is 10" in c.detail for c in res.failure.checks))

    def test_cycle_detected(self):
        nodes = [
            fx.ct("a", 1, 8, 1.0, 0.0),
            fx.add("b", "a", "c"),
            fx.add("c", "b", "a"),
        ]
        req = fx.request(nodes, ["b"], fx.rules(), tolerance={"b": 1.0})
        res = precheck(req)
        self.assertFalse(res.feasible)
        self.assertEqual(res.failure.reason, "invalid_request")
        self.assertTrue(any("cycle" in c.detail for c in res.failure.checks))

    def test_dangling_reference(self):
        nodes = [fx.ct("a", 1, 8, 1.0, 0.0), fx.add("b", "a", "ghost")]
        req = fx.request(nodes, ["b"], fx.rules(), tolerance={"b": 1.0})
        res = precheck(req)
        self.assertFalse(res.feasible)
        self.assertTrue(any("unknown input" in c.detail for c in res.failure.checks))

    def test_missing_output(self):
        res = precheck(fx.request(
            [fx.ct("a", 1, 8, 1.0, 0.0)], ["nope"], fx.rules(),
            tolerance={"nope": 1.0}))
        self.assertFalse(res.feasible)
        self.assertTrue(any("not a graph node" in c.detail
                            for c in res.failure.checks))


if __name__ == "__main__":
    unittest.main()
