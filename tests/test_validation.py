import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from _helpers import ArchiveTestCase, book, manifest, page, receipt

from receipt_archive import ParseError, check_file, check_manifest, render_text
from receipt_archive.__main__ import main

WINDOW = ("2026-11-30 08:00", "2026-11-30 20:00")


def run_main(argv):
    """Run the CLI with stdout/stderr captured; return (code, out, err)."""

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def rec(rid, pattern, **kw):
    return receipt(rid, pattern, WINDOW[0], WINDOW[1], **kw)


def good_manifest():
    return manifest(
        [book("A", [page("1", ["X"]), page("2", ["X"])])],
        [rec("R1", ["X"])],
        confirmed_receipts={"R1": {"page": "A:2"}},
    )


class ValidationTests(ArchiveTestCase):
    def test_unknown_top_level_key(self):
        data = good_manifest()
        data["extra"] = 1
        with self.assertRaises(ParseError):
            self.build(data)

    def test_duplicate_ids(self):
        data = manifest([book("A", [page("1", ["X"])])], [rec("R1", ["X"]), rec("R1", ["X"])])
        with self.assertRaises(ParseError):
            self.build(data)

    def test_page_order_mismatch(self):
        data = manifest(
            [
                {
                    "id": "A",
                    "page_order": ["1", "2"],
                    "pages": [{"ref": "1", "marks": ["X"]}],
                }
            ],
            [rec("R1", ["X"])],
        )
        with self.assertRaises(ParseError):
            self.build(data)

    def test_voided_unknown_page(self):
        data = manifest(
            [book("A", [page("1", ["X"])])], [rec("R1", ["X"])], voided_pages=["A:9"]
        )
        with self.assertRaises(ParseError):
            self.build(data)

    def test_ambiguous_bare_ref_rejected(self):
        data = manifest(
            [book("A", [page("1", ["X"])])],
            [rec("R1", ["X"])],
            confirmed_receipts={"R1": {"page": "1"}},
        )
        with self.assertRaises(ParseError):
            self.build(data)

    def test_unknown_locale(self):
        data = manifest(
            [book("A", [page("1", ["X"])])],
            [receipt("R1", ["X"], WINDOW[0], WINDOW[1], locale="Mars/Olympus")],
        )
        with self.assertRaises(ParseError):
            self.build(data)

    def test_transition_index_out_of_range(self):
        data = manifest(
            [book("A", [page("1", ["X"])])],
            [rec("R1", ["X"])],
            transitions=[{"book": "A", "at_index": 5}],
        )
        with self.assertRaises(ParseError):
            self.build(data)

    def test_confirmation_for_unknown_receipt(self):
        data = manifest(
            [book("A", [page("1", ["X"])])],
            [rec("R1", ["X"])],
            confirmed_receipts={"R9": {"page": "A:1"}},
        )
        with self.assertRaises(ParseError):
            self.build(data)

    def test_confirmation_on_voided_page_is_contradiction(self):
        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["X"])])],
            [rec("R1", ["X"]), rec("R2", ["X"])],
            confirmed_receipts={"R1": {"page": "A:1"}},
            voided_pages=["A:1"],
        )
        report = check_manifest(data)
        self.assertFalse(report.feasible)
        self.assertIn("R1", report.failed_receipts())


class CliTests(unittest.TestCase):
    def _write(self, data):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(data, handle)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_check_file_roundtrip(self):
        path = self._write(good_manifest())
        report = check_file(path)
        self.assertTrue(report.feasible)
        self.assertEqual(report.possible_pages("R1"), ("A:2",))

    def test_main_exit_codes_and_json(self):
        ok = self._write(good_manifest())
        code, out, _ = run_main([ok])
        self.assertEqual(code, 0)
        self.assertIn("feasible: True", out)

        bad_data = manifest(
            [book("A", [page("1", ["X"])])], [rec("R1", ["X"]), rec("R2", ["X"])]
        )
        bad = self._write(bad_data)
        self.assertEqual(run_main([bad])[0], 1)
        code, out, _ = run_main([bad, "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertFalse(payload["feasible"])
        self.assertEqual(payload["conflicts"][0]["receipts"], ["R1", "R2"])

    def test_main_parse_error_exit(self):
        path = self._write({"books": []})
        code, out, err = run_main([path])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)
        self.assertEqual(out, "")

    def test_main_missing_file(self):
        code, _, err = run_main(["/nonexistent/manifest.json"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_render_text_mentions_conflict(self):
        bad_data = manifest(
            [book("A", [page("1", ["X"])])], [rec("R1", ["X"]), rec("R2", ["X"])]
        )
        report = check_manifest(bad_data)
        text = render_text(report)
        self.assertIn("conflicts:", text)
        self.assertIn("R1", text)
        self.assertIn("R2", text)

    def test_render_text_lists_pairings(self):
        report = check_manifest(good_manifest(), include_pairings=True)
        text = render_text(report)
        self.assertIn("legal pairings listed: 1", text)


if __name__ == "__main__":
    unittest.main()
