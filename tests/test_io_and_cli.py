"""JSON 持久化往返、生成产物与 CLI 的测试。"""

import contextlib
import io as io_stdlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from forensic_recipe import (  # noqa: E402
    CaseFormatError,
    analyze_case,
    case_from_dict,
    case_to_dict,
    load_case,
)
from forensic_recipe.cli import run as cli_run  # noqa: E402
from forensic_recipe.synthetic import (  # noqa: E402
    SCENARIO_NAMES,
    build_scenario,
    generate_all,
)

ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class SyntheticArtifactTests(unittest.TestCase):
    def test_generate_all_json_roundtrip_and_statuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = generate_all(tmp)
            self.assertTrue(manifest_path.exists())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(set(manifest["scenarios"]), set(SCENARIO_NAMES))
            for name in SCENARIO_NAMES:
                with self.subTest(scenario=name):
                    expected = build_scenario(name)[1]["expected_status"]
                    path = Path(tmp) / f"{name}.json"
                    self.assertTrue(path.exists())
                    case = load_case(path)
                    result = analyze_case(case)
                    self.assertEqual(result.status, expected)
                    # manifest 中记录的预期与测试构造器一致
                    self.assertEqual(
                        manifest["scenarios"][name]["expectation"]["expected_status"],
                        expected,
                    )

    def test_case_dict_in_memory_roundtrip(self):
        case, _ = build_scenario("twist_alias_flip")
        data = case_to_dict(case)
        rebuilt = case_from_dict(data)
        self.assertEqual(rebuilt.query_ink_ids, case.query_ink_ids)
        self.assertEqual(len(rebuilt.colorants), len(case.colorants))
        self.assertEqual(analyze_case(rebuilt).status, "necessarily_different")

    def test_repository_data_directory_artifacts(self):
        """若已运行 ``python3 -m forensic_recipe.synthetic``，校验仓库内产物。"""
        data_dir = ROOT / "data" / "synthetic"
        manifest_path = data_dir / "manifest.json"
        if not manifest_path.exists():
            self.skipTest("data/synthetic 尚未生成；运行 python3 -m forensic_recipe.synthetic")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for name, info in manifest["scenarios"].items():
            with self.subTest(scenario=name):
                case = load_case(data_dir / info["file"])
                result = analyze_case(case)
                self.assertEqual(
                    result.status, info["expectation"]["expected_status"]
                )


class CliTests(unittest.TestCase):
    def test_cli_json_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.json"
            generate_all(tmp)
            buf = io_stdlib.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_run([str(Path(tmp) / "same_recipe.json"), "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["status"], "necessarily_same")
            self.assertIn("same_recipe_witness", payload)

    def test_cli_text_report_and_out_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            generate_all(tmp)
            out_report = Path(tmp) / "report.json"
            buf = io_stdlib.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_run(
                    [str(Path(tmp) / "twist_switch_contradiction.json"),
                     "--out", str(out_report)]
                )
            self.assertEqual(rc, 0)
            text = buf.getvalue()
            self.assertIn("整次测量矛盾", text)
            self.assertTrue(out_report.exists())
            report = json.loads(out_report.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "measurement_contradiction")

    def test_cli_missing_file_returns_2(self):
        err = io_stdlib.StringIO()
        with contextlib.redirect_stderr(err):
            rc = cli_run(["/nonexistent/case.json"])
        self.assertEqual(rc, 2)
        self.assertIn("错误", err.getvalue())


class SchemaValidationTests(unittest.TestCase):
    def test_bad_schema_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.json"
            p.write_text(json.dumps({"schema": "unknown/9.9", "bands": ["a"]}),
                         encoding="utf-8")
            with self.assertRaises(CaseFormatError):
                load_case(p)

    def test_unknown_paper_reference_rejected(self):
        data = case_to_dict(build_scenario("same_recipe")[0])
        data["records"][0]["paper_id"] = "P_GHOST"
        with self.assertRaises(ValueError):
            case_from_dict(data)

    def test_saturated_index_out_of_range_rejected(self):
        data = case_to_dict(build_scenario("same_recipe")[0])
        data["records"][0]["saturated_bands"] = [99]
        with self.assertRaises(ValueError):
            case_from_dict(data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
