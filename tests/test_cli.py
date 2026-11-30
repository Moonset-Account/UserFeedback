"""The packaged example must stay runnable and produce the documented shape."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from claimcheck.__main__ import main
from examples.sample_case import CASE


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class ExampleCaseTests(unittest.TestCase):
    def write_case(self, directory: str, payload: dict) -> str:
        path = os.path.join(directory, "case.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        return path

    def test_cli_accepts_example_and_reports_three_sections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_case(tmp, CASE)
            code, out, err = run_cli([path])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertTrue(payload["transfers"])
        self.assertTrue(payload["claims"])
        self.assertTrue(payload["reasons"])
        self.assertIn("coat", payload["ownership"])

    def test_cli_separates_claims_file(self) -> None:
        case_without_claims = {k: v for k, v in CASE.items() if k != "claims"}
        with tempfile.TemporaryDirectory() as tmp:
            case_path = self.write_case(tmp, case_without_claims)
            claims_path = os.path.join(tmp, "claims.json")
            with open(claims_path, "w", encoding="utf-8") as handle:
                json.dump(CASE["claims"], handle)
            code, out, err = run_cli([case_path, claims_path])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(len(payload["claims"]), len(CASE["claims"]))

    def test_cli_rejects_malformed_case(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_case(
                tmp,
                {"items": [{"item_id": "a"}],
                 "tickets": [{"ticket_id": "r", "kind": "replacement"}]},
            )
            code, out, err = run_cli([path])
        self.assertEqual(code, 1)
        self.assertIn("replacement_without_items", err)


if __name__ == "__main__":
    unittest.main()
