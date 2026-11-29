import unittest

from _helpers import ArchiveTestCase, book, manifest, page, receipt

from receipt_archive import check_manifest

WINDOW = ("2026-11-30 08:00", "2026-11-30 20:00")


def rec(rid, pattern, start=WINDOW[0], end=WINDOW[1], **kw):
    return receipt(rid, pattern, start, end, **kw)


class VoidedPageTests(ArchiveTestCase):
    def test_voided_page_never_takes_stock(self):
        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["X"])])],
            [rec("R1", ["X"])],
            voided_pages=[{"book": "A", "ref": "1"}],
        )
        report = check_manifest(data)
        self.assertEqual(report.possible_pages("R1"), ("A:2",))

    def test_voided_page_conflict_when_only_option(self):
        data = manifest(
            [book("A", [page("1", ["X"])])],
            [rec("R1", ["X"])],
            voided_pages=["A:1"],
        )
        report = check_manifest(data)
        self.assertFalse(report.feasible)
        self.assertIn("voided", report.conflicts[0].reason)

    def test_handover_voids_pages_at_transition(self):
        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["X"]), page("3", ["X"])])],
            [rec("R1", ["X"])],
            transitions=[
                {"book": "A", "at_index": 2, "voided_at_transition": ["2", "3"]}
            ],
        )
        report = check_manifest(data)
        self.assertEqual(report.possible_pages("R1"), ("A:1",))


class ConfirmedReceiptTests(ArchiveTestCase):
    def test_confirmed_page_pins_the_receipt(self):
        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["X"])])],
            [rec("R1", ["X"]), rec("R2", ["X"])],
            confirmed_receipts={"R1": {"page": "A:2"}},
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)
        self.assertEqual(report.possible_pages("R1"), ("A:2",))
        self.assertEqual(report.possible_pages("R2"), ("A:1",))
        self.assertEqual(report.forced_relations(), {"R1": "A:2", "R2": "A:1"})

    def test_confirmed_instant_filters_by_time(self):
        data = manifest(
            [
                book(
                    "A",
                    [
                        page(
                            "1",
                            ["X"],
                            available=[
                                {
                                    "locale": "Asia/Shanghai",
                                    "start": "2026-11-30 08:00",
                                    "end": "2026-11-30 12:00",
                                }
                            ],
                        ),
                        page(
                            "2",
                            ["X"],
                            available=[
                                {
                                    "locale": "Asia/Shanghai",
                                    "start": "2026-11-30 12:00",
                                    "end": "2026-11-30 20:00",
                                }
                            ],
                        ),
                    ],
                )
            ],
            [rec("R1", ["X"])],
            confirmed_receipts={"R1": "2026-11-30T15:00:00+08:00"},
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)
        self.assertEqual(report.possible_pages("R1"), ("A:2",))

    def test_confirmed_page_beats_pattern_mismatch_with_warning(self):
        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["Z"])])],
            [rec("R1", ["X"])],
            confirmed_receipts={"R1": {"page": "A:2"}},
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)
        self.assertEqual(report.possible_pages("R1"), ("A:2",))
        self.assertTrue(any("does not occur" in w for w in report.warnings))

    def test_two_confirmations_on_one_page_conflict(self):
        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["X"])])],
            [rec("R1", ["X"]), rec("R2", ["X"])],
            confirmed_receipts={"R1": {"page": "A:1"}, "R2": {"page": "A:1"}},
        )
        report = check_manifest(data)
        self.assertFalse(report.feasible)
        self.assertEqual(report.failed_receipts(), ("R1", "R2"))
        self.assertIn("more than once", report.conflicts[0].reason)

    def test_confirmed_instant_outside_window_conflicts(self):
        data = manifest(
            [book("A", [page("1", ["X"])])],
            [rec("R1", ["X"])],
            confirmed_receipts={"R1": "2026-11-30T23:00:00+08:00"},
        )
        report = check_manifest(data)
        self.assertFalse(report.feasible)
        self.assertEqual(report.failed_receipts(), ("R1",))
        self.assertIn("outside the receipt window", report.conflicts[0].reason)
        self.assertEqual(list(report.conflicts[0].available_pages), [])


class ConflictTests(ArchiveTestCase):
    def test_hall_deficient_core_is_reported_minimal(self):
        """Three receipts share two pages; a fourth is independent."""

        data = manifest(
            [
                book(
                    "A",
                    [
                        page("1", ["X"]),
                        page("2", ["X"]),
                        page("3", ["Y"]),
                    ],
                )
            ],
            [rec("R1", ["X"]), rec("R2", ["X"]), rec("R3", ["X"]), rec("R4", ["Y"])],
        )
        report = check_manifest(data)
        self.assertFalse(report.feasible)
        conflict = report.conflicts[0]
        self.assertEqual(list(conflict.receipts), ["R1", "R2", "R3"])
        self.assertEqual(
            sorted(conflict.available_pages), [("A", "1"), ("A", "2")]
        )
        self.assertEqual(conflict.deficiency, 1)
        self.assertEqual(report.failed_receipts(), ("R1", "R2", "R3"))

    def test_receipt_with_no_candidate_is_named(self):
        data = manifest(
            [book("A", [page("1", ["X"])])],
            [rec("R1", ["X"]), rec("R2", ["W"])],
        )
        report = check_manifest(data)
        self.assertFalse(report.feasible)
        self.assertEqual(report.failed_receipts(), ("R2",))
        self.assertEqual(list(report.conflicts[0].available_pages), [])

    def test_feasible_reports_no_conflicts(self):
        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["X"])])],
            [rec("R1", ["X"]), rec("R2", ["X"])],
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)
        self.assertEqual(report.conflicts, ())
        self.assertEqual(report.failed_receipts(), ())


class TimeAvailabilityTests(ArchiveTestCase):
    def test_receipt_window_and_page_window_must_overlap(self):
        data = manifest(
            [
                book(
                    "A",
                    [
                        page(
                            "1",
                            ["X"],
                            available=[
                                {
                                    "locale": "Asia/Shanghai",
                                    "start": "2026-11-30 21:00",
                                    "end": "2026-12-01 01:00",
                                }
                            ],
                        )
                    ],
                )
            ],
            [rec("R1", ["X"], "2026-11-30 08:00", "2026-11-30 20:00")],
        )
        report = check_manifest(data)
        self.assertFalse(report.feasible)

    def test_midnight_page_window_meets_receipt_window(self):
        data = manifest(
            [
                book(
                    "A",
                    [
                        page(
                            "1",
                            ["X"],
                            available=[
                                {
                                    "locale": "Asia/Shanghai",
                                    "start": "2026-11-30 22:00",
                                    "end": "2026-12-01 02:00",
                                }
                            ],
                        )
                    ],
                )
            ],
            [rec("R1", ["X"], "2026-12-01 01:00", "2026-12-01 03:00")],
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)


class HandoverOrderTests(ArchiveTestCase):
    def test_book_sequence_limits_windows_when_swap_time_known(self):
        """Book B entered service at 12:00, after the receipt window closed."""

        data = manifest(
            [
                book("A", [page("1", ["X"])]),
                book("B", [page("1", ["X"])]),
            ],
            [rec("R1", ["X"], "2026-11-30 09:00", "2026-11-30 10:00")],
            transitions=[
                {
                    "book": "A",
                    "at_index": 1,
                    "voided_at_transition": [],
                    "at": "2026-11-30T12:00:00+08:00",
                }
            ],
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)
        self.assertEqual(report.possible_pages("R1"), ("A:1",))

    def test_window_straddling_the_handover_can_read_either_book(self):
        """A receipt spanning the swap may be filled from either side."""

        data = manifest(
            [book("A", [page("1", ["X"])]), book("B", [page("1", ["X"])])],
            [rec("R1", ["X"], "2026-11-30 11:00", "2026-11-30 13:00")],
            transitions=[
                {
                    "book": "A",
                    "at_index": 1,
                    "voided_at_transition": [],
                    "at": "2026-11-30T12:00:00+08:00",
                }
            ],
        )
        report = check_manifest(data)
        self.assertEqual(report.possible_pages("R1"), ("A:1", "B:1"))

    def test_receipt_after_swap_cannot_use_outgoing_book(self):
        data = manifest(
            [book("A", [page("1", ["X"])]), book("B", [page("1", ["X"])])],
            [rec("R1", ["X"], "2026-11-30 13:00", "2026-11-30 14:00")],
            transitions=[
                {
                    "book": "A",
                    "at_index": 1,
                    "voided_at_transition": [],
                    "at": "2026-11-30T12:00:00+08:00",
                }
            ],
        )
        report = check_manifest(data)
        self.assertEqual(report.possible_pages("R1"), ("B:1",))


if __name__ == "__main__":
    unittest.main()
