"""CLI 入口测试：报告输出与 error 级 finding 的退出码语义。"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from handover_acceptance.cli import main

FIXTURE = (
    Path(__file__).resolve().parent.parent
    / "examples"
    / "synthetic_state.json"
)


class CliTest(unittest.TestCase):
    def test_cli_prints_report_and_returns_one_on_errors(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            exit_code = main([str(FIXTURE)])
        # 合成夹具包含 error 级 finding，退出码必须为 1
        self.assertEqual(exit_code, 1)
        report = json.loads(buffer.getvalue())
        self.assertGreater(report["summary"]["findings_error"], 0)

    def test_cli_writes_output_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.json"
            exit_code = main([str(FIXTURE), "-o", str(output)])
            self.assertEqual(exit_code, 1)
            saved = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(saved["device_id"], "SYN-LAB-DEVICE-0001")

    def test_cli_clean_table_returns_zero(self) -> None:
        clean = {
            "schema_version": 1,
            "device_id": "dev-clean",
            "pages": [
                {"page_id": "p1", "total_fields": 2, "internal_ranges": [[2, 3]]}
            ],
            "modes": [
                {
                    "mode_id": "normal",
                    "safe": False,
                    "inherits": [],
                    "inherit_detail": "public",
                    "page_grants": [
                        {"page_id": "p1", "detail": "public"}
                    ],
                }
            ],
            "boot_defaults": {
                "soft_reset": "normal",
                "hard_reset": "normal",
            },
            "accessories": [],
            "role_claims": [{"claim_id": "c1", "roles": ["r1"]}],
            "switch_rules": [
                {
                    "from_mode": "normal",
                    "event": "soft_reset",
                    "to_mode": "normal",
                    "roles": None,
                }
            ],
            "approved_processes": [
                {
                    "process_id": "proc",
                    "role_claim": "c1",
                    "entry_mode": "normal",
                    "reset_event": "soft_reset",
                    "hot_unplug": None,
                    "events": ["soft_reset"],
                    "approved_pages": ["p1"],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "clean.json"
            state_path.write_text(
                json.dumps(clean), encoding="utf-8"
            )
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                exit_code = main([str(state_path)])
            self.assertEqual(exit_code, 0)
            report = json.loads(buffer.getvalue())
            self.assertEqual(report["summary"]["findings_error"], 0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
