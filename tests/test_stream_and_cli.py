"""JSON-stream adapter and CLI end-to-end tests."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from throttle_compliance import (
    check_compliance,
    config_from_dict,
    events_from_records,
)
from throttle_compliance.report import report_to_dict, report_to_json

S = 1_000_000_000


class StreamAdapterTests(unittest.TestCase):
    def test_round_trips_a_small_stream(self):
        document = {
            "config": {
                "late_cap_ns": 5 * S,
                "rules_by_party": {
                    "caller": [
                        {
                            "rule_id": "r1",
                            "window_ns": 10 * S,
                            "max_acks": 1,
                            "effective_from_ns": 0,
                            "effective_to_ns": None,
                        }
                    ]
                },
            },
            "events": [
                {
                    "event_id": "r0",
                    "kind": "request",
                    "party": "callee",
                    "ts_ns": 1 * S,
                    "correlation_id": "c0",
                },
                {
                    "event_id": "a0",
                    "kind": "ack",
                    "party": "caller",
                    "ts_ns": 2 * S,
                    "correlation_id": "c0",
                    "seq": 1,
                },
                {
                    "event_id": "r1",
                    "kind": "request",
                    "party": "callee",
                    "ts_ns": 3 * S,
                    "correlation_id": "c1",
                },
                {
                    "event_id": "a1",
                    "kind": "ack",
                    "party": "caller",
                    "ts_ns": 4 * S,
                    "correlation_id": "c1",
                },
            ],
        }
        cfg = config_from_dict(document["config"])
        events = events_from_records(document["events"])
        report = check_compliance(events, cfg)
        self.assertEqual(report.find("a0").state.value, "released")
        self.assertEqual(report.find("a1").state.value, "throttled")
        self.assertFalse(report.is_compliant)
        payload = report_to_dict(report)
        self.assertEqual(payload["order"], ["r0", "a0", "r1", "a1"])
        self.assertEqual(payload["exhaustions"][0]["trigger_event_id"], "a1")
        self.assertEqual(payload["exhaustions"][0]["event_ids"], ["a0"])
        json.loads(report_to_json(report))  # must be valid JSON

    def test_unknown_kind_is_rejected(self):
        with self.assertRaises(ValueError):
            events_from_records(
                [
                    {
                        "event_id": "x",
                        "kind": "shout",
                        "party": "caller",
                        "ts_ns": 1,
                        "correlation_id": "c",
                    }
                ]
            )

    def test_missing_field_is_rejected(self):
        with self.assertRaises(ValueError):
            events_from_records(
                [{"event_id": "x", "kind": "ack", "party": "caller", "ts_ns": 1}]
            )

    def test_string_timestamp_is_rejected(self):
        with self.assertRaises(TypeError):
            events_from_records(
                [
                    {
                        "event_id": "x",
                        "kind": "ack",
                        "party": "caller",
                        "ts_ns": "1",
                        "correlation_id": "c",
                    }
                ]
            )


def _cli_env():
    env = dict(os.environ)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
    return env, root


class CliTests(unittest.TestCase):
    def _run(self, payload, *extra):
        env, root = _cli_env()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "stream.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            return subprocess.run(
                [sys.executable, "-m", "throttle_compliance", path, *extra],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
            )

    def _payload(self, max_acks):
        return {
            "config": {
                "late_cap_ns": 5 * S,
                "rules_by_party": {
                    "caller": [
                        {
                            "rule_id": "r1",
                            "window_ns": 100 * S,
                            "max_acks": max_acks,
                            "effective_from_ns": 0,
                        }
                    ]
                },
            },
            "events": [
                {"event_id": "r0", "kind": "request", "party": "callee",
                 "ts_ns": S, "correlation_id": "c0"},
                {"event_id": "a0", "kind": "ack", "party": "caller",
                 "ts_ns": 2 * S, "correlation_id": "c0"},
            ],
        }

    def test_compliant_run_exits_zero(self):
        result = self._run(self._payload(2))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["compliant"])
        self.assertEqual(report["steps"][1]["state"], "released")

    def test_violation_run_exits_one(self):
        result = self._run(self._payload(1) | {"events": self._payload(1)["events"] + [
            {"event_id": "r1", "kind": "request", "party": "callee",
             "ts_ns": 3 * S, "correlation_id": "c1"},
            {"event_id": "a1", "kind": "ack", "party": "caller",
             "ts_ns": 4 * S, "correlation_id": "c1"},
        ]})
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report["compliant"])
        self.assertEqual(report["findings"][0]["code"], "quota_exceeded")

    def test_malformed_input_exits_two(self):
        result = self._run({"events": [{"event_id": "x", "kind": "ack"}]})
        self.assertEqual(result.returncode, 2)
        self.assertIn("error", result.stderr)

    def test_compact_flag(self):
        result = self._run(self._payload(2), "--compact")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("\n  ", result.stdout.strip())


if __name__ == "__main__":
    unittest.main()
