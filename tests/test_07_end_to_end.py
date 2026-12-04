"""End-to-end tests: full publish pipeline and the documented demo entry point."""

import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import routepublish as rp  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class EndToEndPublishTests(unittest.TestCase):
    def test_full_pipeline_campus(self):
        net = rp.synthetic.build_campus_network()
        pub = rp.publish_network(net)

        # The headline guarantee: every ticket class rechecks equal.
        self.assertTrue(pub.report.all_passed)
        self.assertEqual(
            {c.ticket_class for c in pub.report.ticket_checks}, {"STD", "VIP"}
        )
        # And no confidential token escaped anywhere public.
        self.assertTrue(pub.privacy.ok)
        pub.ensure_verified()  # does not raise

        # A concrete headline journey: STD 东门 -> 图书馆 uses the folded
        # L1+internal-transfer+L2 connection with total 18 minutes.
        plan = pub.plan("STD", "P_GATE", "P_LIB")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.total_minutes, 18)
        self.assertEqual(plan.legs[0].first_line, "L1")
        self.assertEqual(plan.legs[0].last_line, "L2")

        # VIP can use the fast mall->stadium L3 connection (2 minutes).
        fast = pub.plan("VIP", "P_MALL", "P_STAD")
        self.assertEqual(fast.total_minutes, 2)
        # STD reaches the library from the mall via the L2 internal run (14).
        std_mall_lib = pub.plan("STD", "P_MALL", "P_LIB")
        self.assertIsNotNone(std_mall_lib)
        self.assertEqual(std_mall_lib.total_minutes, 14)
        # In this directed fixture P_MALL -> P_STAD is VIP-only (L3); the
        # automatic recheck has already confirmed both engines agree it is
        # unreachable for STD.
        self.assertIsNone(pub.plan("STD", "P_MALL", "P_STAD"))
        # The VIP fast leg really is the VIP-only L3 connection.
        self.assertEqual([l.first_line for l in fast.legs], ["L3"])

    def test_documented_builder_flow(self):
        """Mirror the README quick-start using only the public API."""
        net = (
            rp.NetworkBuilder()
            .add_stop("GATE", "园区大门")
            .add_stop("TOWN", "访客中心")
            .add_internal_stop("DEPOT", "中心库区")
            .add_line("R1", "接驳一号线")
            .add_segment("edge-1", "R1", "GATE", "DEPOT", 4, ["DAY"])
            .add_segment("edge-2", "R1", "DEPOT", "TOWN", 6, ["DAY"])
            .set_ticket_classes(["DAY"])
            .build()
        )
        publication = rp.publish_network(net)
        self.assertTrue(publication.report.all_passed)
        plan = publication.plan("DAY", "GATE", "TOWN")
        self.assertEqual(plan.total_minutes, 10)
        self.assertIn("园区大门", plan.description)
        self.assertNotIn("中心库区", plan.description)
        doc = publication.public_document()
        self.assertEqual(doc["connections"][0]["minutes"], 10)

    def test_demo_module_runs_successfully(self):
        """The offline demo ``python3 -m routepublish`` must exit 0."""
        proc = subprocess.run(
            [sys.executable, "-m", "routepublish"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
        self.assertIn("ALL CHECKS PASSED", proc.stdout)
        self.assertIn('"all_passed": true', proc.stdout)
        self.assertIn('"ok": true', proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
