"""Tests for the JSON-in/JSON-out API and the ``python -m line_configurator``
command line interface (run as real subprocesses against the workspace)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from line_configurator import (  # noqa: E402
    ConfigProblem,
    PowerTable,
    configure_payload,
    load_problem,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def tiny_payload():
    return {
        "name": "tiny",
        "total_power": 6,
        "max_level_diff": 1,
        "carriers": [
            {"name": "c0", "frequency": 1.0,
             "table": {"levels": [0, 1, 2, 3], "powers": [0, 2, 5, 9]}},
            {"name": "c1", "frequency": 2.0,
             "table": {"levels": [0, 1, 2, 3], "powers": [0, 1, 3, 6]}},
        ],
        "bands": [{"name": "all", "power_limit": 20, "start": 0, "end": 2}],
    }


class TestJsonApi(unittest.TestCase):
    def test_configure_payload_exact(self):
        out = configure_payload(tiny_payload(), with_greedy=False)
        sol = out["solution"]
        self.assertEqual(sol["status"], "optimal")
        self.assertEqual(len(sol["levels"]), 2)
        # Independently rebuild and solve to compare.
        p = ConfigProblem.from_dict(tiny_payload())
        self.assertEqual(sol["levels"], list(__import__("line_configurator").solve_exact(p).levels))
        self.assertIn("problem", out)

    def test_configure_payload_with_greedy_and_steps(self):
        payload = tiny_payload()
        payload["with_greedy"] = True
        out = configure_payload(payload)
        self.assertIn("greedy", out)
        self.assertIn("greedy_steps", out)
        self.assertIsInstance(out["gap_bits"], int)
        self.assertEqual(out["gap_bits"], out["solution"]["bits"] - out["greedy"]["bits"])
        # Every recorded step carries the expected fields.
        for step in out["greedy_steps"]:
            self.assertSetEqual(
                set(step.keys()),
                {"step", "carrier", "from_level", "to_level",
                 "marginal_power", "added_bits"},
            )

    def test_payload_rejects_bad_table(self):
        bad = tiny_payload()
        bad["carriers"][0]["table"] = {"levels": [1, 2], "powers": [1, 2]}
        with self.assertRaises(Exception):
            configure_payload(bad)

    def test_load_and_dump_roundtrip(self):
        from line_configurator import dump_solution, solve_exact

        p = ConfigProblem.from_dict(tiny_payload())
        sol = solve_exact(p)
        with tempfile.TemporaryDirectory() as d:
            prob_path = os.path.join(d, "problem.json")
            sol_path = os.path.join(d, "solution.json")
            with open(prob_path, "w", encoding="utf-8") as fh:
                json.dump(p.to_dict(), fh)
            loaded = load_problem(prob_path)
            dump_solution(sol, sol_path)
            with open(sol_path, "r", encoding="utf-8") as fh:
                written = json.load(fh)
            self.assertEqual(written["levels"], list(sol.levels))
            self.assertEqual(loaded.n, 2)


class TestCli(unittest.TestCase):
    def _run_cli(self, *args, input_text=None, timeout=90):
        env = dict(os.environ)
        env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [sys.executable, "-m", "line_configurator", *args],
            cwd=ROOT,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )

    def test_demo_cli_prints_gap(self):
        proc = self._run_cli("--demo")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("canonical 24-carrier verification", proc.stdout)
        self.assertIn("73 bits/symbol", proc.stdout)
        self.assertIn("65 bits/symbol", proc.stdout)
        self.assertIn("gap      : 8 bit(s)/symbol", proc.stdout)

    def test_stdin_json_with_greedy(self):
        proc = self._run_cli("--greedy", input_text=json.dumps(tiny_payload()))
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIn("solution", data)
        self.assertIn("greedy", data)
        self.assertEqual(data["solution"]["levels"],
                         data["solution"]["levels"])  # sanity: parsed

    def test_input_and_output_files(self):
        with tempfile.TemporaryDirectory() as d:
            in_path = os.path.join(d, "p.json")
            out_path = os.path.join(d, "s.json")
            with open(in_path, "w", encoding="utf-8") as fh:
                json.dump(tiny_payload(), fh)
            proc = self._run_cli("--input", in_path, "--output", out_path)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(os.path.exists(out_path))
            with open(out_path, "r", encoding="utf-8") as fh:
                sol = json.load(fh)
            self.assertEqual(len(sol["levels"]), 2)

    def test_missing_input_errors(self):
        proc = self._run_cli("--input", os.path.join(os.getcwd(), "does-not-exist.json"))
        self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
