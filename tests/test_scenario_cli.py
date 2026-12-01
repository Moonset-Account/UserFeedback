"""File-based scenario tests and CLI smoke tests.

The committed ``examples/*.json`` are the local synthetic verification data;
every one must replay successfully and emit a non-empty trace.  The CLI is
exercised as a subprocess exactly as the README documents.
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mcast_replay import load_scenario, run_scenario

EXAMPLES = REPO_ROOT / "examples"


class ExampleFilesTest(unittest.TestCase):
    def test_all_example_scenarios_replay(self):
        files = sorted(EXAMPLES.glob("*.json"))
        self.assertGreaterEqual(len(files), 6)
        for path in files:
            with self.subTest(scenario=path.name):
                scenario = load_scenario(path)
                result = run_scenario(scenario)
                self.assertGreater(len(result.trace.records), 0)
                # Every record is JSON-serializable (the CLI --json path).
                for rec in result.trace.records:
                    json.dumps(rec, ensure_ascii=False)

    def test_race_example_files_match_builder_order(self):
        exp = run_scenario(load_scenario(EXAMPLES / "race_expiry_first.json"))
        join = run_scenario(load_scenario(EXAMPLES / "race_join_first.json"))
        self.assertTrue(any(r.get("action") == "prune_committed"
                            for r in exp.trace.observations))
        self.assertFalse(any(r.get("action") == "prune_committed"
                             for r in join.trace.observations))
        self.assertTrue(any(r.get("action") == "prune_revoked"
                            for r in join.trace.observations))

    def test_graft_example_has_stale_ack_rejection(self):
        result = run_scenario(load_scenario(EXAMPLES / "upstream_graft.json"))
        rejected = [r for r in result.trace.observations
                     if r.get("action") == "graft_ack_result"
                     and not r.get("matched")]
        self.assertTrue(any(r["reason"] == "stale_neighbor" for r in rejected))

    def test_two_sources_example_has_two_states(self):
        result = run_scenario(load_scenario(EXAMPLES / "two_sources.json"))
        self.assertEqual(len(result.bench.states), 2)


class CliTest(unittest.TestCase):
    def _run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "mcast_replay", *args],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=60,
        )

    def test_run_text_trace(self):
        p = self._run_cli("run", "examples/race_join_first.json")
        self.assertEqual(p.returncode, 0, msg=p.stderr)
        self.assertIn("FORWARD", p.stdout)
        self.assertIn("prune_revoked", p.stdout)
        self.assertIn("race-p-after", p.stdout)
        # Human summary is printed in text mode.
        self.assertIn("forward record(s)", p.stdout)

    def test_run_jsonl_trace_is_pure_json(self):
        p = self._run_cli("run", "examples/race_expiry_first.json", "--json")
        self.assertEqual(p.returncode, 0, msg=p.stderr)
        lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
        self.assertTrue(lines)
        kinds = set()
        for line in lines:
            rec = json.loads(line)
            kinds.add(rec["kind"])
        self.assertIn("forward", kinds)
        self.assertIn("control", kinds)
        self.assertIn("observation", kinds)
        # JSON mode must not include the human summary line.
        self.assertNotIn("forward record(s)", p.stdout)

    def test_demo_command(self):
        p = self._run_cli("demo")
        self.assertEqual(p.returncode, 0, msg=p.stderr)
        self.assertIn("prune_override", p.stdout)
        self.assertIn("FORWARD", p.stdout)

    def test_list_command(self):
        p = self._run_cli("list")
        self.assertEqual(p.returncode, 0, msg=p.stderr)
        for name in ("basic", "override_revoke", "race_expiry_first",
                     "race_join_first", "graft_switch", "two_sources"):
            self.assertIn(name, p.stdout)

    def test_builtin_command(self):
        p = self._run_cli("builtin", "graft_switch", "--json")
        self.assertEqual(p.returncode, 0, msg=p.stderr)
        recs = [json.loads(ln) for ln in p.stdout.splitlines() if ln.strip()]
        self.assertTrue(any(r.get("reason") == "rpf_check_failed"
                            for r in recs if r["kind"] == "drop"))

    def test_missing_file_returns_nonzero(self):
        p = self._run_cli("run", "examples/does_not_exist.json")
        self.assertNotEqual(p.returncode, 0)


if __name__ == "__main__":
    unittest.main()
