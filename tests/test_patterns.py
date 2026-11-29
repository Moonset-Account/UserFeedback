import unittest

from _helpers import ArchiveTestCase, book, manifest, page, receipt

from receipt_archive import ParseError
from receipt_archive.patterns import candidate_positions, normalize_marks


class PatternTests(unittest.TestCase):
    def test_overlap_matches_run_anywhere(self):
        self.assertEqual(candidate_positions(["X"], ["Y", "X", "Z"], mode="overlap"), [1])
        self.assertEqual(
            candidate_positions(["X", "Y"], ["Q", "X", "Y", "R"], mode="overlap"), [1]
        )

    def test_strict_requires_whole_page(self):
        self.assertEqual(candidate_positions(["X", "Y"], ["Q", "X", "Y"], mode="strict"), [])
        self.assertEqual(candidate_positions(["X", "Y"], ["X", "Y"], mode="strict"), [0])

    def test_wildcard_matches_exactly_one_mark(self):
        self.assertEqual(candidate_positions(["X", "*"], ["X", "Q"], mode="strict"), [0])
        self.assertEqual(candidate_positions(["X", "*"], ["X"], mode="overlap"), [])

    def test_case_insensitive_and_multiple_positions(self):
        self.assertEqual(
            candidate_positions(["x"], ["x", "X", "Y"], mode="overlap"), [0, 1]
        )
        self.assertEqual(
            candidate_positions(["X"], ["x", "Y"], mode="overlap"), [0]
        )

    def test_repeated_pattern_kept(self):
        self.assertEqual(
            candidate_positions(["X", "X"], ["X", "X", "X"], mode="overlap"), [0, 1]
        )

    def test_bad_marks_rejected(self):
        with self.assertRaises(ParseError):
            normalize_marks("XY")
        with self.assertRaises(ParseError):
            normalize_marks(["X", "  "])
        with self.assertRaises(ParseError):
            normalize_marks(["X", None])
        with self.assertRaises(ParseError):
            candidate_positions(["X"], ["X"], mode="fuzzy")


class PatternModeInArchiveTests(ArchiveTestCase):
    def data(self):
        return manifest(
            [book("A", [page("1", ["X", "Y"]), page("2", ["Q", "X", "Y"])])],
            [receipt("R", ["X", "Y"], "2026-01-01 08:00", "2026-01-01 10:00")],
        )

    def test_overlap_finds_both_pages(self):
        from receipt_archive import check_manifest

        report = check_manifest(self.data(), pattern_mode="overlap")
        self.assertEqual(report.possible_pages("R"), ("A:1", "A:2"))

    def test_strict_finds_only_same_length_page(self):
        from receipt_archive import check_manifest

        report = check_manifest(self.data(), pattern_mode="strict")
        self.assertEqual(report.possible_pages("R"), ("A:1",))


if __name__ == "__main__":
    unittest.main()
