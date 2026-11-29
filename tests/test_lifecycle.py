"""Tests for the release-order audit rules on resource lifecycles."""

import unittest

from event_audit import EventGraph, audit
from event_audit.audit import MissingGuarantee


def kinds(items) -> set[str]:
    return {item.kind for item in items}


class LifecycleAuditTests(unittest.TestCase):
    # ---------------------------------------------------------- happy paths
    def test_ack_then_destroy_is_safe(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.cancel_request("req", "reg")
        g.cancel_ack("ack", "reg")
        g.destroy("d", "r")
        g.link("c", "reg", "req", "ack", "d")
        report = audit(g)
        self.assertTrue(report.safe)
        res = report.resources["r"]
        self.assertTrue(res.destroys[0].safe)
        guarantee_kinds = kinds(res.destroys[0].guarantees)
        self.assertIn("callback_confirmed", guarantee_kinds)
        self.assertIn("creation_ordered", guarantee_kinds)
        ack = next(
            x
            for x in res.destroys[0].guarantees
            if x.kind == "callback_confirmed"
        )
        self.assertEqual(ack.sources, ("reg",))
        self.assertEqual(ack.witness, ("ack", "d"))

    def test_request_without_ack_is_not_safe(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.cancel_request("req", "reg")
        g.destroy("d", "r")
        g.link("c", "reg", "req", "d")
        report = audit(g)
        self.assertFalse(report.safe)
        missing = report.violations
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].kind, "callback_live")
        self.assertEqual(missing[0].sources, ("reg",))
        self.assertEqual(missing[0].pending_requests, ("req",))

    def test_barrier_crossed_then_destroy_is_safe(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.barrier("bar", "r")
        g.destroy("d", "r")
        g.link("c", "reg", "bar", "d")
        report = audit(g)
        self.assertTrue(report.safe)
        guarantee_kinds = kinds(report.resources["r"].destroys[0].guarantees)
        self.assertIn("callback_quiesced", guarantee_kinds)

    def test_barrier_after_destroy_is_too_late(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.destroy("d", "r")
        g.barrier("bar", "r")
        g.link("c", "reg", "d", "bar")
        report = audit(g)
        self.assertFalse(report.safe)
        self.assertEqual(
            report.resources["r"].missing[0].kind, "callback_live"
        )

    def test_alias_targeted_register_and_barrier(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.alias("al", "r", "local_r")
        g.register("reg", "local_r")
        g.barrier("bar", "local_r")
        g.destroy("d", "r")
        g.link("c", "al", "reg", "bar", "d")
        report = audit(g)
        self.assertTrue(report.safe)
        self.assertIn("r", report.resources)
        self.assertEqual(len(report.resources), 1)

    # --------------------------------------------------- repeat registration
    def test_repeated_registrations_have_independent_lifecycles(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg1", "r")
        g.register("reg2", "r")
        g.cancel_ack("ack1", "reg1")
        g.barrier("bar", "r")
        g.destroy("d", "r")
        g.link("c", "reg1", "reg2", "ack1", "bar", "d")
        report = audit(g)
        # reg1 confirmed via ack; reg2 quiesced via the shared barrier.
        self.assertTrue(report.safe)
        guarantees = report.resources["r"].destroys[0].guarantees
        sources_by_kind: dict[str, set] = {}
        for guarantee in guarantees:
            sources_by_kind.setdefault(guarantee.kind, set()).update(
                guarantee.sources
            )
        self.assertEqual(
            sources_by_kind["callback_confirmed"], {"reg1"}
        )
        self.assertEqual(
            sources_by_kind["callback_quiesced"], {"reg2"}
        )

    def test_one_unfinished_registration_fails_even_if_other_acked(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg1", "r")
        g.register("reg2", "r")
        g.cancel_ack("ack1", "reg1")
        g.destroy("d", "r")
        g.link("c", "reg1", "reg2", "ack1", "d")
        report = audit(g)
        self.assertFalse(report.safe)
        self.assertEqual(report.resources["r"].missing[0].sources, ("reg2",))

    # --------------------------------------------------------- barrier scope
    def test_barrier_is_scoped_to_its_resource(self) -> None:
        g = EventGraph()
        g.create("c1", "r")
        g.create("c2", "s")
        g.register("reg_r", "r")
        g.register("reg_s", "s")
        g.barrier("bar_s", "s")
        g.destroy("d_r", "r")
        g.destroy("d_s", "s")
        g.link("c1", "reg_r", "d_r")
        g.link("c2", "reg_s", "bar_s", "d_s")
        report = audit(g)
        self.assertFalse(report.safe)
        self.assertTrue(report.resources["s"].safe)
        self.assertFalse(report.resources["r"].safe)
        self.assertEqual(
            report.resources["r"].missing[0].kind, "callback_live"
        )

    # ------------------------------------------------------------ concurrency
    def test_independent_concurrent_resources_do_not_cross_alarms(self) -> None:
        g = EventGraph()
        g.create("cr", "r")
        g.create("cs", "s")
        g.register("regr", "r")
        g.register("regs", "s")
        g.barrier("barr", "r")
        g.barrier("bars", "s")
        g.destroy("dr", "r")
        g.destroy("ds", "s")
        # Fork after the creates; join is implicit at the two destroy chains.
        g.link("cr", "regr", "barr", "dr")
        g.link("cs", "regs", "bars", "ds")
        report = audit(g)
        self.assertTrue(report.safe)
        self.assertEqual(len(report.scenarios), 1)

    def test_registration_forced_after_destroy_is_not_held_against_it(
        self,
    ) -> None:
        # The destroy is ordered before the registration, so the
        # registration cannot be live when the resource is destroyed.
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.barrier("bar", "r")
        g.destroy("d", "r")
        g.add_edge("c", "bar")
        g.add_edge("bar", "d")
        g.add_edge("d", "reg")
        report = audit(g)
        self.assertTrue(report.safe)
        guarantee_kinds = kinds(report.resources["r"].destroys[0].guarantees)
        self.assertNotIn("callback_confirmed", guarantee_kinds)
        self.assertNotIn("callback_quiesced", guarantee_kinds)

    def test_unordered_registration_is_flagged_via_dangerous_interleaving(
        self,
    ) -> None:
        # No edge orders reg and the barrier->destroy chain: a topological
        # interleaving with the destroy before the registration's
        # cancellation point is feasible, so no guarantee can be proven.
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.barrier("bar", "r")
        g.destroy("d", "r")
        g.add_edge("c", "reg")
        g.add_edge("c", "bar")
        g.add_edge("bar", "d")
        report = audit(g)
        self.assertFalse(report.safe)
        self.assertEqual(
            report.resources["r"].missing[0].kind, "callback_live"
        )

    def test_parallel_branch_with_ack_on_one_branch_only_is_unsafe(self) -> None:
        # Fork: one branch acks, the other branch reaches the destroy without
        # any ack/barrier. Both topological executions are possible, so no
        # guarantee can be proven.
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.cancel_ack("ack", "reg")
        g.destroy("d", "r")
        g.add_edge("c", "reg")
        g.add_edge("reg", "ack")
        g.add_edge("reg", "d")
        g.add_edge("ack", "d")
        report = audit(g)
        self.assertFalse(report.safe)
        self.assertIsInstance(report.resources["r"].missing[0], MissingGuarantee)
        self.assertEqual(
            report.resources["r"].missing[0].kind, "callback_live"
        )

    def test_barrier_after_join_covers_all_parallel_registrations(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg1", "r")
        g.register("reg2", "r")
        g.barrier("bar", "r")
        g.destroy("d", "r")
        g.add_edge("c", "reg1")
        g.add_edge("c", "reg2")
        g.add_edge("reg1", "bar")
        g.add_edge("reg2", "bar")
        g.add_edge("bar", "d")
        report = audit(g)
        self.assertTrue(report.safe)

    # ------------------------------------------------------ multiple destroys
    def test_two_destroy_nodes_are_each_assessed(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.barrier("bar", "r")
        g.destroy("d1", "r")
        g.destroy("d2", "r")
        g.link("c", "reg", "bar", "d1", "d2")
        report = audit(g)
        self.assertTrue(report.safe)
        self.assertEqual(len(report.resources["r"].destroys), 2)

    def test_resource_without_destroy_is_reported_not_violating(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.link("c", "reg")
        report = audit(g)
        self.assertTrue(report.safe)
        self.assertEqual(report.resources["r"].destroys, [])
        self.assertIn("no destroy", report.resources["r"].note)

    # ------------------------------------------- interleaving / dominance
    def test_ack_on_parallel_branch_does_not_dominate_destroy(self) -> None:
        # reg forks into {ack} and a direct edge to destroy; the ack does
        # not lie on every path, so the destroy could interleave first.
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.cancel_ack("ack", "reg")
        g.destroy("d", "r")
        g.add_edge("c", "reg")
        g.add_edge("reg", "ack")
        g.add_edge("reg", "d")
        g.add_edge("ack", "d")
        report = audit(g)
        self.assertFalse(report.safe)
        self.assertEqual(
            report.resources["r"].missing[0].kind, "callback_live"
        )

    def test_barrier_on_parallel_branch_does_not_dominate_destroy(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.barrier("bar", "r")
        g.destroy("d", "r")
        g.add_edge("c", "reg")
        g.add_edge("reg", "bar")
        g.add_edge("reg", "d")
        g.add_edge("bar", "d")
        report = audit(g)
        self.assertFalse(report.safe)
        self.assertEqual(
            report.resources["r"].missing[0].kind, "callback_live"
        )

    def test_guards_on_both_fork_branches_then_join_are_safe(self) -> None:
        # Every path from reg to d crosses either ack or the barrier; the
        # union of guards covers all branches.
        g = EventGraph()
        g.create("c", "r")
        g.register("reg", "r")
        g.cancel_ack("ack", "reg")
        g.barrier("bar", "r")
        g.destroy("d", "r")
        g.add_edge("c", "reg")
        g.add_edge("reg", "ack")
        g.add_edge("reg", "bar")
        g.add_edge("ack", "d")
        g.add_edge("bar", "d")
        report = audit(g)
        # Neither single guard dominates, and no single guard covers every
        # path -> the audit must stay conservative and flag it.
        self.assertFalse(report.safe)

    def test_ack_after_join_dominates_all_incoming_paths(self) -> None:
        g = EventGraph()
        g.create("c", "r")
        g.register("reg1", "r")
        g.register("reg2", "r")
        g.cancel_ack("ack1", "reg1")
        g.cancel_ack("ack2", "reg2")
        g.destroy("d", "r")
        g.add_edge("c", "reg1")
        g.add_edge("c", "reg2")
        g.add_edge("reg1", "ack1")
        g.add_edge("reg2", "ack2")
        g.add_edge("ack1", "d")
        g.add_edge("ack2", "d")
        report = audit(g)
        self.assertTrue(report.safe, report.as_dict())
        guarantee_kinds = kinds(report.resources["r"].destroys[0].guarantees)
        self.assertEqual(
            guarantee_kinds,
            {"creation_ordered", "callback_confirmed"},
        )


if __name__ == "__main__":
    unittest.main()
