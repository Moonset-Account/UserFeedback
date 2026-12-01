"""Public API surface, CLI demo and README presence checks."""

import contextlib
import io
import json
import os
import unittest

import forensic_ts
from forensic_ts.cli import main as cli_main
from forensic_ts.synthetic import all_scenarios


WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestPublicSurface(unittest.TestCase):
    def test_all_documented_names_exported(self):
        for name in [
            "RoundingMode", "RoundingSpec", "Field", "RuleKind", "Anchor",
            "Interval", "MediumProfile", "Observation", "CopyTool", "Batch",
            "BUILTIN_TOOLS", "solve_batch", "diagnose", "check_file",
            "verify_explanation", "BatchResult", "ConflictReport",
            "Explanation", "Witness",
            "build_consistent_three_media_scenario",
            "build_reversal_conflict_scenario",
            "build_rounding_conflict_scenario",
            "build_interleaved_scenario",
        ]:
            self.assertTrue(hasattr(forensic_ts, name), f"missing public name {name}")

    def test_builtin_catalog_has_two_field_rules(self):
        self.assertGreaterEqual(len(forensic_ts.BUILTIN_TOOLS), 4)
        for tool in forensic_ts.BUILTIN_TOOLS:
            self.assertIsInstance(tool.created, forensic_ts.RuleKind)
            self.assertIsInstance(tool.modified, forensic_ts.RuleKind)

    def test_all_synthetic_scenarios_run(self):
        # Smoke-test every shipped scenario through the public API.
        for sc in all_scenarios():
            result = forensic_ts.solve_batch(sc.batch, check_files=False)
            self.assertIsInstance(result.consistent, bool)
            if result.consistent:
                for expl in result.explanations:
                    self.assertTrue(expl.verified, sc.name)
            else:
                self.assertTrue(result.diagnoses, sc.name)
                for report in result.diagnoses:
                    self.assertIn(report.kind, ("reversal", "rounding", "mixed"))
                    self.assertTrue(report.core, sc.name)


class TestCli(unittest.TestCase):
    def test_demo_consistent_scenario_exit_zero(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["demo", "--scenario", "consistent-three-media"])
        self.assertEqual(rc, 0)
        self.assertIn("结论：整批可由同一次复制解释", buf.getvalue())

    def test_demo_conflict_scenario_exit_two(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["demo", "--scenario", "reversal-order-conflict"])
        self.assertEqual(rc, 2)
        self.assertIn("分类=reversal", buf.getvalue())

    def test_demo_json_is_parseable(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["demo", "--scenario", "rounding-offset-conflict", "--json"])
        self.assertEqual(rc, 2)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["scenario"], "rounding-offset-conflict")
        self.assertFalse(payload["result"]["consistent"])
        self.assertTrue(payload["result"]["conflicts"])

    def test_unknown_scenario_exit_one(self):
        with contextlib.redirect_stdout(io.StringIO()):
            rc = cli_main(["demo", "--scenario", "does-not-exist"])
        self.assertEqual(rc, 1)


class TestReadme(unittest.TestCase):
    def test_readme_documents_api_and_verification(self):
        path = os.path.join(WORKSPACE, "README.md")
        self.assertTrue(os.path.isfile(path), "README.md required")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for needle in [
            "python3 -m unittest discover -s tests",
            "solve_batch",
            "diagnose",
            "RoundingSpec",
            "冲突",
            "整数秒见证",
            "README",
        ]:
            self.assertIn(needle, text, f"README missing {needle!r}")


if __name__ == "__main__":
    unittest.main()
