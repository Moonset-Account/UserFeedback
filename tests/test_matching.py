import unittest

from _helpers import ArchiveTestCase, book, brute_force_pairings, manifest, page, receipt

from receipt_archive import check_manifest, pairings_for_claim

WINDOW = ("2026-11-30 08:00", "2026-11-30 20:00")


def rec(rid, pattern, *, book_id=None):
    return receipt(rid, pattern, WINDOW[0], WINDOW[1], book_id=book_id)


class PossiblePagesTests(ArchiveTestCase):
    def test_possible_pages_are_only_witnessed_ones(self):
        """R2 fits both pages, R1 only page 1, so R1 is pinned to page 1."""

        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["X", "Z"]), page("3", ["Z"])])],
            [rec("R1", ["X"]), rec("R2", ["X", "Z"])],
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)
        self.assertEqual(report.possible_pages("R1"), ("A:1",))
        self.assertEqual(report.possible_pages("R2"), ("A:2",))
        self.assertEqual(report.forced_relations(), {"R1": "A:1", "R2": "A:2"})

        # Ground truth: exhaustively enumerate pairings.
        _, pairings = brute_force_pairings(data)
        self.assertEqual(len(pairings), 1)
        self.assertEqual(pairings[0], {"R1": ("A", "1"), "R2": ("A", "2")})

    def test_possible_pages_never_exceed_witnessed_pairings(self):
        """Brute force must agree with every reported possible page."""

        data = manifest(
            [book("A", [page("1", ["X", "Y"]), page("2", ["Y"]), page("3", ["X"])])],
            [rec("R1", ["X"]), rec("R2", ["Y"])],
        )
        report = check_manifest(data)
        _, pairings = brute_force_pairings(data)
        witnessed = {
            rid: {p[rid] for p in pairings} for rid in ("R1", "R2")
        }
        for rid in ("R1", "R2"):
            self.assertEqual(
                set(report.feasible_pages[rid]), witnessed[rid], msg=rid
            )

    def test_only_pages_that_join_a_full_pairing_count(self):
        """A page that no complete pairing can reach is not a possible page.

        R2 can read page 1 or page 2, but R1 can only read page 1, so R2
        is pushed onto page 2 in the single legal pairing.
        """

        data = manifest(
            [book("A", [page("1", ["X", "Y"]), page("2", ["Y"])])],
            [rec("R1", ["X"]), rec("R2", ["Y"])],
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)
        self.assertEqual(report.possible_pages("R1"), ("A:1",))
        self.assertEqual(report.possible_pages("R2"), ("A:2",))
        self.assertEqual(report.forced_relations(), {"R1": "A:1", "R2": "A:2"})
        _, pairings = brute_force_pairings(data)
        self.assertEqual(len(pairings), 1)

    def test_forced_relation_appears_in_every_pairing(self):
        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["Y"])])],
            [rec("R1", ["X"]), rec("R2", ["Y"])],
        )
        report = check_manifest(data, include_pairings=True)
        self.assertEqual(report.forced_relations(), {"R1": "A:1", "R2": "A:2"})
        _, pairings = brute_force_pairings(data)
        for pairing in pairings:
            self.assertEqual(pairing, {"R1": ("A", "1"), "R2": ("A", "2")})

    def test_no_forced_relation_when_symmetric(self):
        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["X"])])],
            [rec("R1", ["X"]), rec("R2", ["X"])],
        )
        report = check_manifest(data)
        self.assertEqual(report.forced_relations(), {})
        self.assertEqual(report.possible_pages("R1"), ("A:1", "A:2"))
        self.assertEqual(report.possible_pages("R2"), ("A:1", "A:2"))


class MatchingIsOneToPageTests(ArchiveTestCase):
    def test_same_serial_in_two_books_is_two_pages(self):
        """Both books restart at 1: A:1 and B:1 are distinct physical pages.

        With one receipt per page there are two pairings, so nothing is
        forced; a third receipt would make the shortage visible.
        """

        data = manifest(
            [
                book("A", [page("1", ["X"])]),
                book("B", [page("1", ["X"])]),
            ],
            [rec("R1", ["X"]), rec("R2", ["X"])],
        )
        report = check_manifest(data)
        self.assertTrue(report.feasible)
        self.assertEqual(report.possible_pages("R1"), ("A:1", "B:1"))
        self.assertEqual(report.possible_pages("R2"), ("A:1", "B:1"))
        self.assertEqual(report.forced_relations(), {})
        _, pairings = brute_force_pairings(data)
        self.assertEqual(len(pairings), 2)

        # A third receipt has only two physical pages to share.
        crowded = manifest(
            [book("A", [page("1", ["X"])]), book("B", [page("1", ["X"])])],
            [rec("R1", ["X"]), rec("R2", ["X"]), rec("R3", ["X"])],
        )
        crowded_report = check_manifest(crowded)
        self.assertFalse(crowded_report.feasible)
        self.assertEqual(crowded_report.failed_receipts(), ("R1", "R2", "R3"))

    def test_book_pinned_receipt_sees_one_book(self):
        data = manifest(
            [book("A", [page("1", ["X"])]), book("B", [page("1", ["X"])])],
            [rec("R1", ["X"], book_id="B")],
        )
        report = check_manifest(data)
        self.assertEqual(report.possible_pages("R1"), ("B:1",))


class PairingEnumerationTests(ArchiveTestCase):
    def test_enumeration_matches_exhaustive_search(self):
        data = manifest(
            [
                book(
                    "A",
                    [page("1", ["X"]), page("2", ["X", "Y"]), page("3", ["Y"])],
                ),
                book("B", [page("1", ["X", "Y"]), page("2", ["Z"])]),
            ],
            [rec("R1", ["X"]), rec("R2", ["Y"]), rec("R3", ["Z"])],
        )
        report = check_manifest(data, include_pairings=True)
        allowed, expected = brute_force_pairings(data)
        got = {tuple(sorted(p.items())) for p in report.pairings}
        want = {tuple(sorted(p.items())) for p in expected}
        self.assertEqual(got, want)
        self.assertFalse(report.pairings_truncated)

    def test_pairings_for_claim(self):
        data = manifest(
            [book("A", [page("1", ["X"]), page("2", ["X"])])],
            [rec("R1", ["X"]), rec("R2", ["X"])],
        )
        archive = self.build(data)
        found, truncated = pairings_for_claim(archive, "R1", "A:2")
        self.assertFalse(truncated)
        self.assertEqual(found, [{"R1": ("A", "2"), "R2": ("A", "1")}])

    def test_pairings_for_impossible_claim(self):
        data = manifest(
            [book("A", [page("1", ["X"])])],
            [rec("R1", ["X"]), rec("R2", ["Y"])],
        )
        archive = self.build(data)
        found, _ = pairings_for_claim(archive, "R1", "A:1")
        self.assertEqual(found, [])  # R2 has no page at all


if __name__ == "__main__":
    unittest.main()
