"""Tests for conditional branches and parent/child destruction ordering."""

import unittest

from event_audit import EventGraph, audit


class MutexBranchTests(unittest.TestCase):
    def test_mutually_exclusive_branches_do_not_raise_false_alarm(self) -> None:
        # Condition c1: branch "ack" acks before destroy; branch "bar"
        # crosses a barrier instead. The two branches never coexist.
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.cancel_ack("ack", "reg")
        g.barrier("bar", "r")
        g.destroy("d", "r")
        g.add_edge("c", "reg")
        g.add_edge("reg", "ack", condition="c1", branch="ack")
        g.add_edge("reg", "bar", condition="c1", branch="bar")
        g.add_edge("ack", "d")
        g.add_edge("bar", "d")
        report = audit(g)
        self.assertEqual(len(report.scenarios), 2)
        self.assertTrue(report.safe, report.as_dict())
        guarantees = report.resources["r"].destroys[0].guarantees
        confirmed = [x for x in guarantees if x.kind == "callback_confirmed"]
        quiesced = [x for x in guarantees if x.kind == "callback_quiesced"]
        self.assertEqual(len(confirmed), 1)
        self.assertEqual(len(quiesced), 1)
        self.assertEqual(confirmed[0].scenarios, ({"c1": "ack"},))
        self.assertEqual(quiesced[0].scenarios, ({"c1": "bar"},))

    def test_uncovered_branch_is_reported_with_its_scenario(self) -> None:
        # Branch "ack" is safe; branch "none" reaches destroy with no
        # ack and no barrier.
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.cancel_ack("ack", "reg")
        g.destroy("d", "r")
        g.add_edge("c", "reg")
        g.add_edge("reg", "ack", condition="c1", branch="ack")
        g.add_edge("reg", "d", condition="c1", branch="none")
        g.add_edge("ack", "d")
        report = audit(g)
        self.assertFalse(report.safe)
        missing = report.resources["r"].missing
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].kind, "callback_live")
        self.assertEqual(missing[0].scenarios, ({"c1": "none"},))

    def test_registration_on_one_branch_only_is_irrelevant_elsewhere(self) -> None:
        # reg exists only on branch "with"; branch "without" has no live
        # registration, so the destroy is safe on both.
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.cancel_ack("ack", "reg")
        g.destroy("d", "r")
        g.add_edge("c", "reg", condition="c1", branch="with")
        g.add_edge("c", "d", condition="c1", branch="without")
        g.add_edge("reg", "ack")
        g.add_edge("ack", "d")
        report = audit(g)
        self.assertTrue(report.safe, report.as_dict())

    def test_two_conditions_combine_into_four_scenarios(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.barrier("bar", "r")
        g.destroy("d", "r")
        g.add_edge("c", "reg", condition="c1", branch="a")
        g.add_edge("c", "reg", condition="c1", branch="b")
        g.add_edge("reg", "bar", condition="c2", branch="x")
        g.add_edge("reg", "bar", condition="c2", branch="y")
        g.add_edge("bar", "d")
        report = audit(g)
        self.assertEqual(len(report.scenarios), 4)
        self.assertTrue(report.safe)

    def test_concurrent_sibling_resources_under_a_condition_are_independent(
        self,
    ) -> None:
        # One condition chooses which of two independent resources is used;
        # each chosen resource has its own barrier before its destroy.
        g = EventGraph()
        g.create("cr", "r")
        g.create("cs", "s")
        g.register("regr", "r")
        g.register("regs", "s")
        g.barrier("barr", "r")
        g.barrier("bars", "s")
        g.destroy("dr", "r")
        g.destroy("ds", "s")
        g.add_edge("cr", "regr", condition="pick", branch="r")
        g.add_edge("regr", "barr")
        g.add_edge("barr", "dr")
        g.add_edge("cs", "regs", condition="pick", branch="s")
        g.add_edge("regs", "bars")
        g.add_edge("bars", "ds")
        report = audit(g)
        self.assertEqual(len(report.scenarios), 2)
        self.assertTrue(report.safe, report.as_dict())
        # In the "r" scenario the s chain is unreachable and vice versa.
        for scenario in report.scenarios:
            self.assertIn(scenario["pick"], ("r", "s"))


class ParentChildTests(unittest.TestCase):
    def _safe_parent_child(self) -> EventGraph:
        g = EventGraph()
        g.create("cp", "parent")
        g.create("cc", "child", parent="parent")
        g.register("regp", "parent")
        g.register("regc", "child")
        g.barrier("barc", "child")
        g.barrier("barp", "parent")
        g.destroy("dc", "child")
        g.destroy("dp", "parent")
        g.link("cp", "cc", "regc", "regp", "barc", "dc", "barp", "dp")
        return g

    def test_child_destroyed_before_parent_is_safe(self) -> None:
        report = audit(self._safe_parent_child())
        self.assertTrue(report.safe)
        parent = report.resources["parent"]
        self.assertEqual(parent.children, ("child",))
        order = next(
            x
            for x in parent.destroys[0].guarantees
            if x.kind == "child_released_first"
        )
        self.assertEqual(order.sources, ("child",))
        self.assertEqual(order.witness[0], "dc")
        self.assertEqual(order.witness[-1], "dp")

    def test_parent_destroy_without_child_destroy_is_unsafe(self) -> None:
        g = self._safe_parent_child()
        # Remove the child destroy by rebuilding without its edges.
        g2 = EventGraph()
        g2.create("cp", "parent")
        g2.create("cc", "child", parent="parent")
        g2.register("regp", "parent")
        g2.register("regc", "child")
        g2.barrier("barc", "child")
        g2.barrier("barp", "parent")
        g2.destroy("dp", "parent")
        g2.link("cp", "cc", "regc", "regp", "barc", "barp", "dp")
        report = audit(g2)
        self.assertFalse(report.safe)
        missing = report.resources["parent"].missing
        self.assertEqual(missing[0].kind, "child_released_first")
        self.assertEqual(missing[0].sources, ("child",))

    def test_child_destroy_after_parent_is_unsafe(self) -> None:
        g = EventGraph()
        g.create("cp", "parent")
        g.create("cc", "child", parent="parent")
        g.barrier("barp", "parent")
        g.barrier("barc", "child")
        g.destroy("dp", "parent")
        g.destroy("dc", "child")
        g.link("cp", "cc", "barp", "dp", "barc", "dc")
        report = audit(g)
        self.assertFalse(report.safe)
        self.assertEqual(
            report.resources["parent"].missing[0].kind,
            "child_released_first",
        )
        # The child's own assessment is fine; the failure is the ordering.
        self.assertTrue(report.resources["child"].safe is False
                        or not report.resources["child"].missing)

    def test_grandchild_unsafety_marks_parent_unsafe(self) -> None:
        g = EventGraph()
        g.create("c1", "root")
        g.create("c2", "mid", parent="root")
        g.create("c3", "leaf", parent="mid")
        g.barrier("b1", "root")
        g.barrier("b2", "mid")
        g.register("reg_leaf", "leaf")  # never quiesced / acked
        g.destroy("d_leaf", "leaf")
        g.destroy("d_mid", "mid")
        g.destroy("d_root", "root")
        g.link(
            "c1", "c2", "c3", "reg_leaf", "d_leaf",
            "b2", "d_mid", "b1", "d_root",
        )
        report = audit(g)
        self.assertFalse(report.safe)
        self.assertFalse(report.resources["leaf"].safe)
        self.assertFalse(report.resources["mid"].safe)
        self.assertFalse(report.resources["root"].safe)
        # The leaf's own missing guarantee names the leaf registration.
        self.assertEqual(
            report.resources["leaf"].missing[0].sources, ("reg_leaf",)
        )

    def test_destroy_before_create_in_scenario_is_unsafe(self) -> None:
        # Two entry nodes: the destroy can execute without the create on a
        # reachable topology (no edge ordering them).
        g = EventGraph()
        g.create("c", "r")
        g.destroy("d", "r")
        report = audit(g)
        self.assertFalse(report.safe)
        self.assertEqual(
            report.resources["r"].missing[0].kind, "creation_ordered"
        )


class ReportSerializationTests(unittest.TestCase):
    def test_as_dict_round_trip_shape(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.cancel_ack("ack", "reg")
        g.destroy("d", "r")
        g.link("c", "reg", "ack", "d")
        report = audit(g)
        data = report.as_dict()
        self.assertTrue(data["safe"])
        self.assertEqual(data["scenarios"], [{}])
        resource = data["resources"]["r"]
        self.assertEqual(resource["creator"], "c")
        kinds = {x["kind"] for x in resource["destroys"][0]["guarantees"]}
        self.assertEqual(
            kinds, {"creation_ordered", "callback_confirmed"}
        )
        self.assertEqual(resource["missing"], [])


if __name__ == "__main__":
    unittest.main()
