"""CLI behavior tests, including a real ``python -m pseudonym_perm`` subprocess."""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_ROOT = _TESTS_DIR.parent
for _p in (str(_ROOT), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pseudonym_perm import DEMO_KEY, DEMO_RESERVED, DEMO_VERSION, PseudonymLibrary  # noqa: E402
from pseudonym_perm.cli import main  # noqa: E402


class CliInProcessTests(unittest.TestCase):
    def test_table_markdown_and_csv(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = main(["table", "--format", "markdown"])
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("小域可复核正反向表", text)
        self.assertIn("| 101 | 0 | 12 → 1 | 1 | 102 |", text)

        out_csv = io.StringIO()
        with contextlib.redirect_stdout(out_csv):
            rc = main(["table", "--format", "csv"])
        self.assertEqual(rc, 0)
        self.assertTrue(out_csv.getvalue().startswith("original_license,"))

    def test_table_write_to_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "table.md"
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = main(["table", "--out", str(target)])
            self.assertEqual(rc, 0)
            self.assertTrue(target.exists())
            self.assertIn("demo-small-v1", target.read_text(encoding="utf-8"))

    def test_encode_decode_through_versions_file(self):
        lib = PseudonymLibrary()
        lib.add_version(DEMO_VERSION, 100, 109, DEMO_RESERVED, key=DEMO_KEY)
        with tempfile.TemporaryDirectory() as tmp:
            versions_path = Path(tmp) / "versions.json"
            lib.save(versions_path)

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = main([
                    "encode", "--versions", str(versions_path),
                    "--version", DEMO_VERSION, "--number", "101",
                ])
            self.assertEqual(rc, 0)
            pseudo = int(out.getvalue().strip())
            self.assertEqual(pseudo, 102)

            out2 = io.StringIO()
            with contextlib.redirect_stdout(out2):
                rc = main([
                    "decode", "--versions", str(versions_path),
                    "--version", DEMO_VERSION, "--number", str(pseudo),
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(int(out2.getvalue().strip()), 101)

    def test_reserved_input_has_clear_cli_failure(self):
        lib = PseudonymLibrary()
        lib.add_version(DEMO_VERSION, 100, 109, DEMO_RESERVED, key=DEMO_KEY)
        with tempfile.TemporaryDirectory() as tmp:
            versions_path = Path(tmp) / "versions.json"
            lib.save(versions_path)
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                rc = main([
                    "encode", "--versions", str(versions_path),
                    "--version", DEMO_VERSION, "--number", "100",
                ])
            self.assertEqual(rc, 2)
            self.assertEqual(stdout.getvalue(), "")
            self.assertIn("保留号 100", stderr.getvalue())
            self.assertIn(DEMO_VERSION, stderr.getvalue())

    def test_unknown_version_cli_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            versions_path = Path(tmp) / "versions.json"
            PseudonymLibrary().save(versions_path)
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                rc = main([
                    "encode", "--versions", str(versions_path),
                    "--version", "ghost", "--number", "101",
                ])
            self.assertEqual(rc, 2)
            self.assertIn("未知版本", stderr.getvalue())


class CliSubprocessTests(unittest.TestCase):
    def test_module_invocation_table(self):
        proc = subprocess.run(
            [sys.executable, "-m", "pseudonym_perm", "table", "--format", "csv"],
            cwd=str(_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertTrue(proc.stdout.startswith("original_license,"))
        self.assertIn("101,0,12->1,1,102,12->0,101", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
