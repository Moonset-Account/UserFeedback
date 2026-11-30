"""End-to-end tests: fixtures loaded from disk through the CLI."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from redact_accept import PRINT, PREVIEW, TEXT, evaluate, load_json_file

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"


class KitchenSinkTests(unittest.TestCase):
    def setUp(self):
        self.scene = load_json_file(str(FIXTURES / "kitchen_sink.json"))
        self.report = evaluate(self.scene)

    def test_pages_and_projections(self):
        self.assertEqual({p.id for p in self.scene.pages}, {"p1", "p2"})
        self.assertEqual(len(self.report.pages), 6)

    def test_p1_preview_covers_both_secret_fields(self):
        p = self.report.page("p1", PREVIEW)
        status = {f.field.id: f.status for f in p.fields}
        self.assertEqual(status["acct"], "covered")
        self.assertEqual(status["ssn"], "covered")
        self.assertEqual(status["note"], "visible")

    def test_p1_text_projection_leaves_ssn_readable(self):
        # c_ssn is visible_on preview+print only, so the text projection must
        # not be affected by it.
        p = self.report.page("p1", TEXT)
        ssn = next(f for f in p.fields if f.field.id == "ssn")
        self.assertEqual(ssn.status, "visible")
        acct = next(f for f in p.fields if f.field.id == "acct")
        self.assertEqual(acct.status, "covered")

    def test_p1_print_uses_bleed_and_shifts(self):
        p = self.report.page("p1", PRINT)
        self.assertEqual(p.boundary, "bleed")
        # bleed [-1,-1,22,22] + print projection (5,5)
        self.assertEqual(p.boundary_rect.as_list(), [4, 4, 22, 22])

    def test_p2_preview_fields_fall_outside_crop(self):
        p = self.report.page("p2", PREVIEW)
        status = {f.field.id: f.status for f in p.fields}
        self.assertEqual(status["acct"], "outside")
        self.assertEqual(status["ssn"], "outside")
        self.assertEqual(status["note"], "visible")

    def test_covers_not_effective_when_outside_crop(self):
        p = self.report.page("p2", PREVIEW)
        by_id = {c.cover.id: c for c in p.covers}
        self.assertFalse(by_id["c_acct"].effective)
        self.assertFalse(by_id["c_ssn"].effective)

    def test_notice_is_false_alarm_on_p2(self):
        p = self.report.page("p2", PREVIEW)
        n = p.notices[0]
        self.assertTrue(n.in_header)
        self.assertTrue(n.false_alarm)

    def test_shared_layer_crop_difference_across_pages(self):
        layers = {s.layer: s for s in self.report.setups}
        self.assertIn("rot90", layers)
        self.assertEqual(layers["rot90"].differences, ("crop",))
        self.assertEqual({v.page_id for v in layers["rot90"].variants}, {"p1", "p2"})

    def test_rotation_chain_matrix_is_quarter_turn(self):
        p = self.report.page("p1", PREVIEW)
        acct = next(f for f in p.fields if f.field.id == "acct")
        # rot90 placement translate(10,0) @ rotate90 == [0,1,-1,0,10,0]
        self.assertEqual(acct.chain.matrix.as_list(), [0, 1, -1, 0, 10, 0])


class LeaksFixtureTests(unittest.TestCase):
    def test_print_only_cover_hides_mail_only_in_print(self):
        report = evaluate(load_json_file(str(FIXTURES / "leaks_and_notices.json")))
        self.assertEqual(report.page("page-1", PREVIEW).fields[1].status, "visible")
        self.assertEqual(report.page("page-1", PRINT).fields[1].status, "covered")
        self.assertEqual(report.page("page-1", TEXT).fields[1].status, "visible")


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        return subprocess.run(
            [sys.executable, "-m", "redact_accept", *args],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
        )

    def test_cli_prints_valid_json(self):
        result = self.run_cli(str(FIXTURES / "kitchen_sink.json"))
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["dataset"], "kitchen-sink")
        self.assertEqual(len(payload["pages"]), 6)

    def test_cli_reports_invalid_dataset(self):
        bad = ROOT / "fixtures" / "_invalid_tmp.json"
        bad.write_text('{"schema": "wrong"}', encoding="utf-8")
        try:
            result = self.run_cli(str(bad))
            self.assertEqual(result.returncode, 2)
            self.assertIn("invalid dataset", result.stderr)
        finally:
            bad.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
