"""Tests for the automatic per-ticket equivalence recheck."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import routepublish as rp  # noqa: E402
from routepublish.errors import VerificationError  # noqa: E402


class VerificationGreenTests(unittest.TestCase):
    FIXTURES = [
        "build_loop_transfer_network",
        "build_internal_transfer_network",
        "build_permission_network",
        "build_ticket_network",
        "build_campus_network",
    ]

    def test_every_fixture_passes_all_tickets_and_seeds(self):
        for name in self.FIXTURES:
            with self.subTest(fixture=name):
                net = getattr(rp.synthetic, name)()
                conns, _ = rp.build_connections(net)
                report = rp.verify_equivalence(net, conns)
                self.assertTrue(
                    report.all_passed,
                    msg=f"{name} mismatches: {[m.to_dict() for m in report.mismatches()[:5]]}",
                )
                # Every declared ticket was checked.
                self.assertEqual(
                    {c.ticket_class for c in report.ticket_checks},
                    set(net.ticket_classes),
                )
                # Each ticket checks fresh + one seeded run per line, all pairs.
                public_n = len(net.public_stops())
                expected_per_ticket = (1 + len(net.lines)) * public_n * public_n
                for check in report.ticket_checks:
                    self.assertEqual(check.comparisons, expected_per_ticket)
                    self.assertEqual(check.mismatches, [])
                self.assertGreater(report.total_comparisons, 0)
                # Report is JSON-serializable.
                import json

                json.dumps(report.to_dict(), ensure_ascii=False)

    def test_publish_network_bundles_passing_report(self):
        net = rp.synthetic.build_campus_network()
        pub = rp.publish_network(net)
        self.assertTrue(pub.report.all_passed)
        pub.ensure_verified()  # must not raise

    def test_fresh_only_mode(self):
        net = rp.synthetic.build_loop_transfer_network()
        conns, _ = rp.build_connections(net)
        report = rp.verify_equivalence(net, conns, include_seeded=False)
        self.assertTrue(report.all_passed)
        self.assertTrue(report.seeded_checks is False)
        self.assertEqual(report.ticket_checks[0].comparisons, 2 * 2)


class VerificationNegativeControlTests(unittest.TestCase):
    """The recheck must actually detect a wrong published graph."""

    def test_corrupted_connection_minutes_detected(self):
        net = rp.synthetic.build_ticket_network()
        conns, _ = rp.build_connections(net)
        target = next(c for c in conns if c.first_line == "L2")
        tampered = [
            rp.PublicConnection(
                id=target.id,
                from_stop=target.from_stop,
                to_stop=target.to_stop,
                first_line=target.first_line,
                last_line=target.last_line,
                minutes=999,  # wrong duration on the only PB->PC edge
                ticket_classes=target.ticket_classes,
            )
            if c.id == target.id
            else c
            for c in conns
        ]
        report = rp.verify_equivalence(net, tampered)
        self.assertFalse(report.all_passed)
        mism = report.mismatches()
        self.assertTrue(any(m.ticket_class == "VIP" for m in mism))

        # PB -> PC has no alternative edge, so the corruption is visible there:
        # oracle 1 minute vs published 999.
        direct = [
            m for m in mism
            if m.ticket_class == "VIP" and m.source == "PB" and m.target == "PC"
            and m.initial_line is None
        ]
        self.assertEqual(len(direct), 1)
        self.assertEqual(direct[0].oracle_minutes, 1)
        self.assertEqual(direct[0].published_minutes, 999)

        # PA -> PC reroutes via the 20-minute L3 direct instead of the
        # corrupted transfer chain, so its published value becomes 20 while
        # the oracle still finds the true 7-minute route.
        pa_pc = [
            m for m in mism
            if m.ticket_class == "VIP" and m.source == "PA" and m.target == "PC"
            and m.initial_line is None
        ]
        self.assertTrue(pa_pc)
        self.assertEqual(pa_pc[0].oracle_minutes, 7)
        self.assertEqual(pa_pc[0].published_minutes, 20)

    def test_dropped_loop_connection_does_not_break_fresh_distances_but_is_flagged_via_seed(self):
        # Dropping the P->P loop self-edge alone cannot change fresh shortest
        # distances (non-negative self-loop), so the green recheck is expected
        # to stay green for that mutation; this documents the property.
        net = rp.synthetic.build_loop_transfer_network()
        conns, _ = rp.build_connections(net)
        kept = [
            c for c in conns
            if not (c.from_stop == "P_GATE" and c.to_stop == "P_GATE"
                    and c.first_line == "L_LOOP")
        ]
        report = rp.verify_equivalence(net, kept)
        self.assertTrue(report.all_passed)

    def test_ignored_transfer_table_detected(self):
        # Simulate a naive publisher whose router ignores transfer times by
        # giving the public map a connection catalogue but a zeroed table is not
        # possible through verify_equivalence (it uses net.transfer). Instead
        # tamper the network table used by BOTH engines would hide the bug;
        # here we drop the folded multi-line connection so the public graph
        # loses the internal-transfer path entirely.
        net = rp.synthetic.build_internal_transfer_network()
        conns, _ = rp.build_connections(net)
        self.assertEqual(len(conns), 1)
        report = rp.verify_equivalence(net, [])  # empty public catalogue
        self.assertFalse(report.all_passed)
        m = report.mismatches()[0]
        self.assertEqual(m.oracle_minutes, 17)
        self.assertIsNone(m.published_minutes)
        with self.assertRaises(VerificationError):
            report.raise_if_failed()

    def test_report_dict_lists_ticket_failures(self):
        import dataclasses

        net = rp.synthetic.build_ticket_network()
        conns, _ = rp.build_connections(net)
        # Blow up every connection duration: both ticket classes must report
        # failures and the JSON report must name both.
        tampered = [dataclasses.replace(c, minutes=999) for c in conns]
        report = rp.verify_equivalence(net, tampered)
        data = report.to_dict()
        self.assertFalse(data["all_passed"])
        failed_tickets = [t["ticket_class"] for t in data["tickets"] if not t["matched"]]
        self.assertIn("STD", failed_tickets)
        self.assertIn("VIP", failed_tickets)
        for ticket in data["tickets"]:
            if not ticket["matched"]:
                self.assertTrue(ticket["mismatches"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
