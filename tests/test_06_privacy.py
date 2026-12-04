"""Tests that every public artifact is free of internal-location tokens."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import routepublish as rp  # noqa: E402
from routepublish.errors import PrivacyLeakError  # noqa: E402


class PrivacyScannerTests(unittest.TestCase):
    def setUp(self):
        self.net = rp.synthetic.build_campus_network()
        self.pub = rp.publish_network(self.net)
        self.secrets = [
            "I_DEPOT_A", "I_DEPOT_B", "I_YARD",
            "一号库区", "二号库区", "内部换乘场",
            "SEG_L1_GATE_A", "SEG_L2_B_YARD",
        ]

    def test_secret_tokens_collected(self):
        tokens = dict(rp.secret_tokens(self.net))
        self.assertIn("I_DEPOT_A", tokens)
        self.assertIn("一号库区", tokens)
        self.assertIn("SEG_L1_GATE_A", tokens)
        # Public stop ids/names are not secret.
        self.assertNotIn("P_GATE", tokens)
        self.assertNotIn("东门", tokens)

    def test_public_document_is_clean(self):
        doc = self.pub.public_document()
        text = json.dumps(doc, ensure_ascii=False)
        for secret in self.secrets:
            self.assertNotIn(secret, text, msg=f"secret {secret!r} leaked in document")
        report = rp.scan_for_leaks(doc, self.net)
        self.assertTrue(report.ok, report.leaks)

    def test_every_generated_plan_is_clean(self):
        plans = self.pub.public_plans()
        self.assertGreater(len(plans), 0)
        for plan in plans:
            text = plan.description + json.dumps(
                plan.to_public_dict(self.net), ensure_ascii=False
            )
            for secret in self.secrets:
                self.assertNotIn(
                    secret, text, msg=f"{plan.ticket_class} {plan.source}->{plan.target}: {secret}"
                )

    def test_publication_privacy_report_clean(self):
        self.assertTrue(self.pub.privacy.ok)
        self.assertEqual(self.pub.privacy.leaks, [])
        data = self.pub.privacy.to_dict()
        self.assertTrue(data["ok"])

    def test_scanner_detects_planted_leak(self):
        dirty = {"description": "路线经过 一号库区 附近"}
        report = rp.scan_for_leaks(dirty, self.net)
        self.assertFalse(report.ok)
        kinds = {l.token_kind for l in report.leaks}
        self.assertIn("internal_stop_name", kinds)
        with self.assertRaises(PrivacyLeakError):
            rp.assert_public_safe(dirty, self.net)

    def test_connection_ids_never_derive_from_internal_data(self):
        for conn in self.pub.connections:
            self.assertRegex(conn.id, r"^PC\d{4}$")
            blob = json.dumps(conn.to_public_dict(self.net), ensure_ascii=False)
            for secret in self.secrets:
                self.assertNotIn(secret, blob)

    def test_scanner_accepts_domain_objects_directly(self):
        conn_report = rp.scan_for_leaks(self.pub.connections[0], self.net)
        self.assertTrue(conn_report.ok, conn_report.leaks)
        plan = self.pub.plan("STD", "P_GATE", "P_LIB")
        plan_report = rp.scan_for_leaks(plan, self.net)
        self.assertTrue(plan_report.ok, plan_report.leaks)

    def test_audit_traces_are_not_in_public_document(self):
        doc = self.pub.public_document()
        doc_text = json.dumps(doc, ensure_ascii=False)
        # Audit trace field names / segment ids must not be serialized.
        self.assertNotIn("segment_ids", doc_text)
        self.assertNotIn("FragmentTrace", doc_text)
        # But the internal audit object itself is available for the library user.
        self.assertTrue(self.pub.traces)
        trace_blob = json.dumps(
            [t.to_audit_dict() for t in self.pub.traces.values()],
            ensure_ascii=False,
        )
        self.assertIn("I_YARD", trace_blob)  # audit is allowed to be internal


class LeakAcrossAllFixturesTests(unittest.TestCase):
    def test_all_fixtures_all_plans_clean(self):
        for name in [
            "build_loop_transfer_network",
            "build_internal_transfer_network",
            "build_permission_network",
            "build_ticket_network",
            "build_campus_network",
        ]:
            with self.subTest(fixture=name):
                net = getattr(rp.synthetic, name)()
                pub = rp.publish_network(net)
                self.assertTrue(pub.privacy.ok, msg=pub.privacy.leaks)
                doc_text = json.dumps(pub.public_document(), ensure_ascii=False)
                for stop in net.internal_stops():
                    self.assertNotIn(stop.id, doc_text)
                    self.assertNotIn(stop.name, doc_text)
                for seg in net.segments:
                    self.assertNotIn(seg.id, doc_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
