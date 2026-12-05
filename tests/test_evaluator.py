"""End-to-end Evaluator tests: execution loop, revealers, reuse and errors."""

import unittest
from fractions import Fraction as F

from expr_eval import (
    AdversarialRevealer,
    Evaluator,
    InputSpec,
    Interval,
    LayerBranch,
    RandomRevealer,
    ScriptedRevealer,
    Verdict,
    add,
    gt,
    input_ref,
    min_expr,
    decide,
)
from tests.test_planner import case_adaptive_nested, case_cheap_safe_y, case_single_input


class TestImmediateBoundary(unittest.TestCase):
    def test_upper_endpoint_equality_decides_false_without_revealer(self):
        ev = Evaluator([case_single_input()])
        result = ev.query(input_ref("x"), 10)  # initial hi == threshold
        self.assertIs(result.verdict, Verdict.FALSE)
        self.assertEqual(result.cost, F(0))
        self.assertEqual(result.reads, ())
        self.assertFalse(result.boolean)
        # A revealer that would explode must never be touched.
        exploding = ScriptedRevealer({})
        result2 = ev.query(input_ref("x"), 10, revealer=exploding)
        self.assertEqual(exploding.call_count, 0)
        self.assertIs(result2.verdict, Verdict.FALSE)

    def test_greater_than_node_as_query(self):
        ev = Evaluator([case_single_input()])
        result = ev.query(gt(input_ref("x"), 10))
        self.assertIs(result.verdict, Verdict.FALSE)
        self.assertEqual(result.threshold, F(10))


class TestScriptedWorlds(unittest.TestCase):
    def test_single_input_branch_worlds(self):
        # Branch 0 -> [4,6] still crosses t=5 and is a leaf -> UNKNOWN.
        ev = Evaluator([case_single_input()])
        r0 = ev.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [0]}))
        self.assertIs(r0.verdict, Verdict.UNKNOWN)
        self.assertTrue(r0.decided is False)
        self.assertIsNone(r0.boolean)
        self.assertEqual(r0.cost, F(1))
        self.assertEqual(len(r0.reads), 1)
        rec = r0.reads[0]
        self.assertEqual((rec.input_id, rec.branch_index, rec.depth), ("x", 0, 1))
        self.assertEqual(rec.interval, Interval(4, 6))
        self.assertEqual(ev.interval_of("x"), Interval(4, 6))

        # Branch 1 -> [6,8] entirely above 5 -> TRUE.
        ev2 = Evaluator([case_single_input()])
        r1 = ev2.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [1]}))
        self.assertIs(r1.verdict, Verdict.TRUE)
        self.assertTrue(r1.boolean)
        self.assertEqual(r1.cost, F(2))
        self.assertEqual(r1.reads[0].branch_index, 1)

    def test_cheap_safe_y_scripted_and_adversarial(self):
        specs, expr = case_cheap_safe_y()

        # Scripted cheap branch y0 -> [0,4]: sum with x initial [0,6] is [0,10],
        # threshold 10 equals the upper endpoint -> direct false.
        ev = Evaluator(specs)
        r = ev.query(expr, 10, revealer=ScriptedRevealer({"y": [0]}))
        self.assertIs(r.verdict, Verdict.FALSE)
        self.assertEqual(r.cost, F(1))
        self.assertEqual([(q.input_id, q.branch_index) for q in r.reads], [("y", 0)])

        # Adversarial nature realizes the minimax worst case: y branch index 1
        # (cost 3) -> still false via hi == 10, total exactly planned W = 3.
        ev_adv = Evaluator(specs)
        adv = AdversarialRevealer(ev_adv.planner, expr, 10, ev_adv.paths_map)
        ra = ev_adv.query(expr, 10, revealer=adv)
        # The plan captured inside the result was computed at the pre-query state.
        self.assertEqual(ra.planned_worst_case_cost, F(3))
        self.assertEqual(ra.cost, ra.planned_worst_case_cost)
        self.assertIs(ra.verdict, Verdict.FALSE)
        self.assertEqual([(q.input_id, q.branch_index) for q in ra.reads], [("y", 1)])
        # After the decisive read the saved state is terminal: no next action.
        self.assertIsNone(ev_adv.plan_next(expr, 10).action)


class TestAdaptiveInterleaving(unittest.TestCase):
    def test_scripted_nested_read_order_and_path_indexing(self):
        specs, expr = case_adaptive_nested()
        ev = Evaluator(specs)
        # Script per input follows one root-to-leaf path:
        #   x: root branch 0 ([0,5]) -> child index 1 ([4,5], cost 1)
        #   y: root branch 1 ([5,6], cost 1)
        script = ScriptedRevealer({"x": [0, 1], "y": [1]})
        r = ev.query(expr, 10, revealer=script)
        sequence = [(q.input_id, q.branch_index, str(q.cost)) for q in r.reads]
        self.assertEqual(
            sequence,
            [("x", 0, "1"), ("x", 1, "1"), ("y", 1, "1")],
        )
        # Final: x in [4,5], y in [5,6] -> sum [9,11] crosses 10; both leaves.
        self.assertEqual(r.interval, Interval(9, 11))
        self.assertIs(r.verdict, Verdict.UNKNOWN)
        self.assertEqual(r.cost, F(3))
        # The script queues were consumed exactly as intended.
        self.assertEqual(script.calls, [("x", 0), ("x", 1), ("y", 1)])
        self.assertEqual(ev.paths_map(), {"x": (0, 1), "y": (1,)})

    def test_adversarial_follows_minimax_worst_path(self):
        specs, expr = case_adaptive_nested()
        ev = Evaluator(specs)
        adv = AdversarialRevealer(ev.planner, expr, 10, ev.paths_map)
        r = ev.query(expr, 10, revealer=adv)
        # Worst path: x0 (cost 1) then costly child x00 (cost 100) -> [0,4],
        # sum with y [0,6] = [0,10] -> false at the upper endpoint.
        self.assertEqual(
            [(q.input_id, q.branch_index, q.cost) for q in r.reads],
            [("x", 0, F(1)), ("x", 0, F(100))],
        )
        self.assertEqual(r.cost, F(101))
        self.assertEqual(r.cost, r.planned_worst_case_cost)
        self.assertIs(r.verdict, Verdict.FALSE)


class TestCrossQueryReuse(unittest.TestCase):
    def test_saved_layer_reused_by_next_query_without_reread(self):
        ev = Evaluator([case_single_input()])
        r1 = ev.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [0]}))
        self.assertEqual(r1.cost, F(1))
        self.assertEqual(ev.paths_map()["x"], (0,))

        # Saved layer [4,6] is a leaf and still crosses t=5: second query
        # exhausts precision with zero new reads; an empty script must not fire.
        r2 = ev.query(input_ref("x"), 5, revealer=ScriptedRevealer({}))
        self.assertIs(r2.verdict, Verdict.UNKNOWN)
        self.assertEqual(r2.cost, F(0))
        self.assertEqual(len(r2.reads), 0)
        self.assertEqual(ev.total_cost, F(1))

        # Same saved interval, new threshold exactly at its upper endpoint ->
        # direct false, still no reads and no revealer needed.
        r3 = ev.query(input_ref("x"), 6)
        self.assertIs(r3.verdict, Verdict.FALSE)
        self.assertEqual(r3.cost, F(0))
        self.assertEqual(ev.total_cost, F(1))

    def test_reuse_across_different_expression_sharing_input(self):
        x = case_single_input()
        y = InputSpec(
            "y", (0, 10),
            [LayerBranch((2, 8), cost=4), LayerBranch((7, 9), cost=5)],
        )
        ev = Evaluator([x, y])
        # First query refines x to branch 0 -> [4,6].
        r1 = ev.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [0]}))
        self.assertIs(r1.verdict, Verdict.UNKNOWN)

        # Second query is a different expression sharing x; x is at a leaf,
        # so the only possible next read is y.  The saved x layer is reused.
        expr2 = add(input_ref("x"), input_ref("y"))
        plan = ev.plan_next(expr2, 10)
        self.assertEqual(plan.action, "y")
        r2 = ev.query(expr2, 10, revealer=ScriptedRevealer({"y": [0]}))
        self.assertEqual([q.input_id for q in r2.reads], ["y"])
        self.assertEqual(ev.paths_map()["x"], (0,))
        self.assertEqual(ev.paths_map()["y"], (0,))
        self.assertEqual(ev.total_cost, r1.cost + r2.cost)
        # x [4,6] + y branch0 [2,8] = [6,14]; t=10 straddles -> unknown (leaf y).
        self.assertEqual(r2.interval, Interval(6, 14))
        self.assertIs(r2.verdict, Verdict.UNKNOWN)

    def test_reset_forgets_layers_and_cost(self):
        ev = Evaluator([case_single_input()])
        ev.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [1]}))
        self.assertEqual(ev.total_cost, F(2))
        ev.reset()
        self.assertEqual(ev.paths_map(), {"x": ()})
        self.assertEqual(ev.total_cost, F(0))
        r = ev.query(input_ref("x"), 10)
        self.assertIs(r.verdict, Verdict.FALSE)


class TestSharedInputWithinExpression(unittest.TestCase):
    def test_one_read_refines_all_occurrences(self):
        spec = case_single_input()
        ev = Evaluator([spec])
        expr = add(input_ref("x"), min_expr(input_ref("x"), 0))
        plan = ev.plan_next(expr, 5)
        self.assertEqual(plan.action, "x")  # deduplicated shared input
        r = ev.query(expr, 5, revealer=ScriptedRevealer({"x": [1]}))
        # x -> [6,8]; min(x,0) is [0,0]; sum -> [6,8] > 5 -> true.
        self.assertIs(r.verdict, Verdict.TRUE)
        self.assertEqual(r.interval, Interval(6, 8))
        self.assertEqual(len(r.reads), 1)


class TestRandomRevealerSmoke(unittest.TestCase):
    def test_seeded_runs_are_consistent(self):
        specs, expr = case_adaptive_nested()
        for seed in range(20):
            ev = Evaluator(specs)
            revealer = RandomRevealer(seed)
            r = ev.query(expr, 10, revealer=revealer)
            self.assertIn(r.verdict, list(Verdict))
            self.assertIs(decide(r.interval, 10), r.verdict)
            self.assertEqual(r.cost, sum((rec.cost for rec in r.reads), F(0)))
            # The last revealed interval per input is exactly its saved interval.
            last_by_input: dict[str, object] = {}
            for rec in r.reads:
                last_by_input[rec.input_id] = rec.interval
            for iid, interval in last_by_input.items():
                self.assertEqual(ev.interval_of(iid), interval)
            self.assertLessEqual(len(revealer.calls), len(r.reads))


class TestErrorHandling(unittest.TestCase):
    def test_unknown_input_raises(self):
        ev = Evaluator([case_single_input()])
        with self.assertRaises(KeyError):
            ev.query(input_ref("ghost"), 1)

    def test_missing_revealer_when_read_needed(self):
        ev = Evaluator([case_single_input()])
        with self.assertRaises(RuntimeError):
            ev.query(input_ref("x"), 5)

    def test_script_index_out_of_range(self):
        ev = Evaluator([case_single_input()])
        with self.assertRaises(IndexError):
            ev.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [9]}))

    def test_script_exhausted(self):
        # x root has 2 branches; script offers one index then a second read is
        # impossible only if the revealed branch has children -- here branch 0
        # is a leaf so the loop stops. Use a nested spec to force exhaustion.
        specs, expr = case_adaptive_nested()
        ev = Evaluator(specs)
        script = ScriptedRevealer({"x": [0]})  # after x0 the planner wants x child
        with self.assertRaises(RuntimeError):
            ev.query(expr, 10, revealer=script)

    def test_bad_revealer_type(self):
        ev = Evaluator([case_single_input()])
        with self.assertRaises(TypeError):
            ev.query(input_ref("x"), 5, revealer=42)

    def test_empty_specs_rejected(self):
        with self.assertRaises(ValueError):
            Evaluator([])

    def test_callable_revealer_adapter(self):
        ev = Evaluator([case_single_input()])
        r = ev.query(input_ref("x"), 5, revealer=lambda iid, branches: 0)
        self.assertIs(r.verdict, Verdict.UNKNOWN)
        self.assertEqual(r.reads[0].branch_index, 0)


if __name__ == "__main__":
    unittest.main()
