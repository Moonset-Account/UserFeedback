import base64
import json
import tempfile
import unittest
from pathlib import Path

from bootstrap_verifier.cli import main as cli_main
from bootstrap_verifier.loader import task_from_dict, load_task
from bootstrap_verifier.api import verify_task


def write_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def fixed_task() -> dict:
    return {
        "task_id": "loader-fixed",
        "release_policy": {"targets": ["x"]},
        "graph": {
            "stages": [
                {
                    "id": "self_loop",
                    "produces": "x",
                    "requires": ["x"],
                    "table": [{"when": ["a"], "output": "a"}],
                }
            ]
        },
        "seeds": [{"id": "seed-a", "artifacts": {"x": "a"}}],
    }


class LoaderCliTests(unittest.TestCase):
    def test_cli_pass_writes_recomputable_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            task_path = write_json(tmp_path / "task.json", fixed_task())
            report_path = tmp_path / "report.json"

            rc = cli_main(["verify", str(task_path), "--output", str(report_path)])
            self.assertEqual(rc, 0)

            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["schema"], "bootstrap-verifier-report/1")
            self.assertTrue(report["passed"])
            self.assertEqual(report["verdict"], "PASS")
            self.assertEqual(report["seeds"][0]["cycle"]["interval_half_open"], [0, 1])
            self.assertEqual(
                report["common_public_artifacts"]["x"]["hex"],
                b"a".hex(),
            )

            loaded = load_task(task_path)
            self.assertEqual(loaded.seeds[0].artifacts["x"], b"a")

    def test_cli_divergence_exit_code_and_json_evidence(self):
        task = {
            "task_id": "loader-divergence",
            "release_policy": {"targets": ["out"]},
            "graph": {
                "stages": [
                    {
                        "id": "keep",
                        "produces": "out",
                        "requires": ["out"],
                        "table": [
                            {"when": ["x"], "output": "x"},
                            {"when": ["y"], "output": "y"},
                        ],
                    }
                ]
            },
            "seeds": [
                {"id": "seed-x", "artifacts": {"out": "x"}},
                {"id": "seed-y", "artifacts": {"out": "y"}},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            task_path = write_json(tmp_path / "task.json", task)
            report_path = tmp_path / "report.json"

            rc = cli_main(["verify", str(task_path), "-o", str(report_path)])
            self.assertEqual(rc, 1)

            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertFalse(report["passed"])
            divergence = report["divergences"][0]
            self.assertEqual(divergence["first_divergence_generation"], 0)
            self.assertEqual(divergence["artifact_id"], "out")
            self.assertEqual(divergence["seed_a_evidence"]["public_hex"], b"x".hex())
            self.assertEqual(divergence["seed_b_evidence"]["public_hex"], b"y".hex())
            self.assertEqual(
                divergence["cycle_intervals"]["seed-x"]["interval_half_open"],
                [0, 1],
            )

    def test_json_metadata_normalizer_and_base64_byte_values(self):
        raw_a = json.dumps(
            {"payload": "stable", "generated_at": "t1"},
            sort_keys=True,
            separators=(",", ":"),
        )
        raw_b = json.dumps(
            {"payload": "stable", "generated_at": "t2"},
            sort_keys=True,
            separators=(",", ":"),
        )
        task_dict = {
            "task_id": "loader-metadata-cycle",
            "release_policy": {
                "targets": ["pkg"],
                "normalizers": {
                    "pkg": {"type": "json_strip_fields", "fields": ["generated_at"]}
                },
            },
            "graph": {
                "stages": [
                    {
                        "id": "rotate",
                        "produces": "pkg",
                        "requires": ["pkg"],
                        "table": [
                            {"when": [raw_a], "output": {"base64": base64.b64encode(raw_b.encode()).decode()}},
                            {"when": [raw_b], "output": {"base64": base64.b64encode(raw_a.encode()).decode()}},
                        ],
                    }
                ]
            },
            "seeds": [
                {"id": "a", "artifacts": {"pkg": raw_a}},
                {"id": "b", "artifacts": {"pkg": raw_b}},
            ],
        }
        task = task_from_dict(task_dict)
        report = verify_task(task)
        self.assertEqual(report.verdict, "PASS")
        self.assertTrue(report.passed)
        self.assertTrue(report.seed_reports[0].internal_polymorphic_cycle)

    def test_invalid_task_file_returns_cli_error_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not valid json", encoding="utf-8")
            rc = cli_main(["verify", str(bad)])
            self.assertEqual(rc, 2)

    def test_malformed_task_structure_returns_cli_error_code(self):
        malformed = {
            "graph": {
                "stages": [
                    {
                        # Missing required stage id.
                        "produces": "x",
                        "requires": ["x"],
                        "table": [{"when": ["a"], "output": "a"}],
                    }
                ]
            },
            "seeds": [{"artifacts": {"x": "a"}}],  # Missing seed id.
        }
        with tempfile.TemporaryDirectory() as tmp:
            task_path = write_json(Path(tmp) / "malformed.json", malformed)
            rc = cli_main(["verify", str(task_path)])
            self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
