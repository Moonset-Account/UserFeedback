"""JSON loading and the command-line interface."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from spareparts_duty import ScenarioError, load_scenario, scenario_from_dict
from spareparts_duty.cli import main


DOCUMENT = {
    "transport_speed": 2.0,
    "sites": [
        {"site_id": "depot", "region": "central", "x": 0, "y": 0, "is_depot": True},
        {"site_id": "north", "region": "north", "x": 0, "y": 4},
    ],
    "parts": [
        {
            "part_id": "SP-1",
            "home_site": "depot",
            "commissioned_at": 0,
            "lifetime_hours": 200,
        }
    ],
    "receipts": [],
    "borrow_links": [{"lender": "depot", "borrower": "north", "max_lead_time": 10}],
    "areas": [
        {
            "area_id": "area-north",
            "site_id": "north",
            "required_parts": 1,
            "support_radius": 5,
            "preparation_lead": 1,
        }
    ],
    "windows": [
        {"window_id": "night", "start": 3, "end": 20, "area_ids": ["area-north"]}
    ],
    "qualifications": [
        {"site_id": "depot", "part_class": "default", "inspection_hours": 0}
    ],
}


def write_temp(document: dict) -> str:
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8"
    )
    json.dump(document, handle)
    handle.close()
    return handle.name


class LoaderTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        scenario = scenario_from_dict(DOCUMENT)
        self.assertEqual(scenario.transport_speed, 2.0)
        self.assertEqual(len(scenario.sites), 2)
        window = scenario.windows[0]
        self.assertEqual(window.area_ids, ("area-north",))
        self.assertEqual(scenario.borrow_links[0].max_lead_time, 10)

    def test_load_from_file(self) -> None:
        path = write_temp(DOCUMENT)
        try:
            scenario = load_scenario(path)
        finally:
            os.unlink(path)
        self.assertEqual(scenario.parts[0].part_id, "SP-1")

    def test_missing_required_list(self) -> None:
        doc = dict(DOCUMENT)
        del doc["windows"]
        with self.assertRaises(ScenarioError) as ctx:
            scenario_from_dict(doc)
        self.assertIn("missing required list", str(ctx.exception))

    def test_unknown_top_level_key(self) -> None:
        doc = dict(DOCUMENT)
        doc["extra"] = 1
        with self.assertRaises(ScenarioError) as ctx:
            scenario_from_dict(doc)
        self.assertIn("unknown field", str(ctx.exception))

    def test_unknown_nested_key(self) -> None:
        doc = json.loads(json.dumps(DOCUMENT))
        doc["sites"][0]["colour"] = "blue"
        with self.assertRaises(ScenarioError) as ctx:
            scenario_from_dict(doc)
        self.assertIn("sites[0]: unknown field", str(ctx.exception))

    def test_missing_nested_field(self) -> None:
        doc = json.loads(json.dumps(DOCUMENT))
        del doc["parts"][0]["home_site"]
        with self.assertRaises(ScenarioError) as ctx:
            scenario_from_dict(doc)
        self.assertIn("missing required field 'home_site'", str(ctx.exception))

    def test_invalid_json_file(self) -> None:
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        )
        handle.write("{not json")
        handle.close()
        try:
            with self.assertRaises(ScenarioError) as ctx:
                load_scenario(handle.name)
        finally:
            os.unlink(handle.name)
        self.assertIn("invalid JSON", str(ctx.exception))


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = write_temp(DOCUMENT)

    def tearDown(self) -> None:
        os.unlink(self.path)

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_validate_ok(self) -> None:
        code, out, _ = self._run(["validate", self.path])
        self.assertEqual(code, 0)
        self.assertIn("valid scenario", out)

    def test_verify_returns_zero_when_covered(self) -> None:
        # travel 4 units at speed 2 = 2h, + preparation 1h = 3h, window 3..20
        code, out, _ = self._run(["verify", self.path])
        self.assertEqual(code, 0)
        self.assertIn("OK", out)

    def test_verify_json(self) -> None:
        code, out, _ = self._run(["verify", self.path, "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["fully_covered"])
        self.assertEqual(payload["windows"][0]["window_id"], "night")

    def test_verify_returns_one_when_short(self) -> None:
        doc = json.loads(json.dumps(DOCUMENT))
        doc["windows"][0]["start"] = 2
        path = write_temp(doc)
        try:
            code, out, _ = self._run(["verify", path])
        finally:
            os.unlink(path)
        self.assertEqual(code, 1)
        self.assertIn("SHORT", out)
        self.assertIn("earliest joint recovery at 3", out)

    def test_ledger_output(self) -> None:
        code, out, _ = self._run(["ledger", self.path, "--at", "1"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["at"], 1)
        self.assertEqual(
            payload["immediately_available"], {"depot": ["SP-1"], "north": []}
        )

    def test_verify_json_when_short(self) -> None:
        doc = json.loads(json.dumps(DOCUMENT))
        doc["windows"][0]["start"] = 2
        path = write_temp(doc)
        try:
            code, out, _ = self._run(["verify", path, "--json"])
        finally:
            os.unlink(path)
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertFalse(payload["fully_covered"])
        self.assertEqual(payload["windows"][0]["earliest_recoverable_at"], 3)

    def test_missing_file_returns_two(self) -> None:
        code, _, err = self._run(["verify", "/nonexistent/scenario.json"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_invalid_document_returns_two(self) -> None:
        path = write_temp({"sites": []})
        try:
            code, _, err = self._run(["validate", path])
        finally:
            os.unlink(path)
        self.assertEqual(code, 2)
        self.assertIn("missing required list", err)


if __name__ == "__main__":
    unittest.main()
