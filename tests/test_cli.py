"""CLI 入口测试：以隔离模式子进程运行，不读取站点包。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests._helpers import base_input

ROOT = Path(__file__).resolve().parents[1]


class CliTest(unittest.TestCase):
    def _run(self, payload: dict) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "input.json"
            output_path = Path(tmp) / "output.json"
            input_path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(ROOT / "audit_cli.py"),
                    str(input_path),
                    "-o",
                    str(output_path),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            body = json.loads(output_path.read_text(encoding="utf-8"))
            return proc.returncode, body

    def test_releasable_input_exit_zero(self) -> None:
        code, body = self._run(base_input())
        self.assertEqual(code, 0)
        self.assertTrue(body["releasable"])
        self.assertEqual(len(body["choices"]), 3)

    def test_unsat_input_exit_one(self) -> None:
        data = base_input()
        # libcrypto 的两个条款分别携带 copyleft / patent_grant，
        # 二者均被禁用 -> 无论怎么选都不可发布
        data["forbidden_obligations"] = ["copyleft", "patent_grant"]
        code, body = self._run(data)
        self.assertEqual(code, 1)
        self.assertFalse(body["releasable"])
        self.assertTrue(body["minimal_core_verified"])
        self.assertTrue(body["conflict_items"])

    def test_invalid_input_exit_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "bad.json"
            input_path.write_text("{not json", encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(ROOT / "audit_cli.py"),
                    str(input_path),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("审核失败", proc.stderr)


if __name__ == "__main__":
    unittest.main()
