"""Public API surface, dict/JSON access, CLI and bundled example checks."""

import contextlib
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import varrestore  # noqa: E402
from varrestore import (  # noqa: E402
    LocationTable,
    Restorer,
    Snapshot,
    VariableResult,
    load_scenario,
    restore_from_dict,
)
from varrestore.cli import main as cli_main  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "debug_session.json"
DEMO = ROOT / "examples" / "demo_debug_session.py"


class TestPublicAPI(unittest.TestCase):
    def test_version_and_all_exports_importable(self):
        self.assertTrue(varrestore.__version__)
        for name in varrestore.__all__:
            self.assertTrue(hasattr(varrestore, name), f"missing export {name}")

    def test_canonical_tuple_and_dict_access(self):
        table, snapshot = load_scenario(FIXTURE)
        result = Restorer(table, snapshot).restore("agree", 0x401020)
        self.assertIsInstance(result, VariableResult)
        value, known_mask = result
        self.assertEqual((value, known_mask), (0x89, 0xFF))
        # String-key access returns the JSON-ready dict value.
        self.assertEqual(result["value"], "0x89")
        self.assertEqual(result["known_mask"], "0xff")
        self.assertEqual(result[0], 0x89)
        with self.assertRaises(KeyError):
            result["does-not-exist"]

    def test_restore_from_dict_one_shot(self):
        scenario = json.loads(FIXTURE.read_text(encoding="utf-8"))
        result = restore_from_dict(scenario, "counter", "0x401060")
        self.assertEqual(result.value, 0x2B)
        self.assertEqual(result.known_mask, 0xFFFFFFFF)

    def test_snapshot_from_dict_helper(self):
        from varrestore import snapshot_from_dict

        snap = snapshot_from_dict({"endianness": "big", "registers": {"r": "0x01"},
                                   "register_widths": {"r": 8}})
        self.assertEqual(snap.endianness.value, "big")
        self.assertEqual(snap.registers.read("r"), (0x01, 8))

    def test_table_add_and_len(self):
        table = LocationTable()
        self.assertEqual(len(table), 0)
        table.add  # callable exists
        self.assertEqual(table.names(), ())


class TestCLI(unittest.TestCase):
    def run_cli(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli_main(argv)
        return code, buf.getvalue()

    def test_cli_restore_json(self):
        code, output = self.run_cli([
            str(FIXTURE), "--variable", "counter", "--pc", "0x401060",
        ])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["value"], "0x2b")
        self.assertEqual(payload["known_mask"], "0xffffffff")

    def test_cli_inline_path_repeated_flags(self):
        code, output = self.run_cli([
            str(FIXTURE), "-n", "x", "-p", "0x401090",
            "--inline", "inner@0x401080",
        ])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["value"], "0xbabe")
        self.assertEqual(payload["inline_path"], ["inner@0x401080"])

    def test_cli_nested_inline(self):
        code, output = self.run_cli([
            str(FIXTURE), "-n", "z", "-p", "0x4010A5",
            "-i", "inner@0x401080", "-i", "inner2@0x4010A0",
        ])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["value"], "0x7e")

    def test_cli_list_variables(self):
        code, output = self.run_cli([str(FIXTURE), "--list-variables"])
        self.assertEqual(code, 0)
        names = output.split()
        self.assertIn("x", names)
        self.assertIn("conf", names)
        # names are deduplicated in the CLI listing.
        self.assertEqual(names.count("x"), 1)

    def test_module_entry_point(self):
        proc = subprocess.run(
            [sys.executable, "-m", "varrestore", str(FIXTURE),
             "-n", "agree", "-p", "0x401020"],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["value"], "0x89")


class TestExampleScript(unittest.TestCase):
    def test_demo_runs_and_reports_conflicts(self):
        proc = subprocess.run(
            [sys.executable, str(DEMO)],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        output = proc.stdout
        self.assertIn("counter", output)
        self.assertIn("0x401060", output)
        self.assertIn("inner@0x401080", output)
        self.assertIn("CONFLICTS = 1", output)
        self.assertIn("bit 4", output)
        self.assertIn("unknown", output.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
