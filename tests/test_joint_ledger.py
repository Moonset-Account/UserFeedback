"""Joint-ledger behaviour: each region looks covered, together they are short."""

from __future__ import annotations

import unittest

from spareparts_duty import (
    BorrowLink,
    Scenario,
    independent_coverage,
    ledger_claims_at,
    parts_on_hand_at,
    verify,
)
from spareparts_duty import results

from fixtures import area, part, qualification, receipt, site, window


def shared_depot(*, window_start: int = 1, radius: float = 2.0) -> Scenario:
    """One central spare both north and south can reach inside their radius."""
    return Scenario(
        sites=(
            site("depot", "central", depot=True),
            site("north", "north", y=1.0),
            site("south", "south", y=-1.0),
        ),
        parts=(part("SP-1", "depot", lifetime=1000),),
        receipts=(),
        borrow_links=(BorrowLink("depot", "north"), BorrowLink("depot", "south")),
        areas=(
            area("area-north", "north", radius=radius),
            area("area-south", "south", radius=radius),
        ),
        windows=(window("night", window_start, 100, ("area-north", "area-south")),),
        qualifications=(qualification("depot"),),
    )


class JointLedgerTests(unittest.TestCase):
    def test_each_area_alone_would_count_the_same_part(self) -> None:
        sc = shared_depot()
        win = sc.windows[0]
        self.assertEqual(independent_coverage(sc, win, "area-north"), 1)
        self.assertEqual(independent_coverage(sc, win, "area-south"), 1)

    def test_joint_verification_counts_the_part_once(self) -> None:
        report = verify(shared_depot())
        win = report.window("night")
        self.assertFalse(win.covered)
        self.assertEqual(win.total_required, 2)
        self.assertEqual(win.total_covered, 1)
        self.assertEqual(win.shortfall, 1)

    def test_losing_area_gets_allocated_elsewhere_diagnostic(self) -> None:
        win = verify(shared_depot()).window("night")
        north = win.area("area-north")
        south = win.area("area-south")
        self.assertEqual(north.covered + south.covered, 1)
        loser = south if south.covered == 0 else north
        winner = north if loser is south else south
        self.assertEqual(loser.shortfall, 1)
        self.assertEqual(
            [e.reason for e in loser.excluded], [results.REASON_ALLOCATED_ELSEWHERE]
        )
        self.assertIn(winner.area_id, loser.excluded[0].detail)

    def test_joint_window_can_never_be_fully_covered(self) -> None:
        win = verify(shared_depot()).window("night")
        self.assertIsNone(win.earliest_recoverable_at)

    def test_two_parts_cover_both_areas(self) -> None:
        sc = Scenario(
            sites=shared_depot().sites,
            parts=(part("SP-1", "depot", lifetime=1000), part("SP-2", "depot", lifetime=1000)),
            receipts=(),
            borrow_links=(BorrowLink("depot", "north"), BorrowLink("depot", "south")),
            areas=(
                area("area-north", "north", radius=2.0),
                area("area-south", "south", radius=2.0),
            ),
            windows=(window("night", 1, 100, ("area-north", "area-south")),),
            qualifications=(qualification("depot"),),
        )
        report = verify(sc)
        self.assertTrue(report.fully_covered)
        parts_used = [
            assigned.part_id
            for area_cov in report.window("night").areas
            for assigned in area_cov.assigned
        ]
        self.assertEqual(sorted(parts_used), ["SP-1", "SP-2"])

    def test_per_area_recovery_is_reported_even_when_joint_is_none(self) -> None:
        sc = shared_depot()
        win = verify(sc).window("night")
        self.assertIsNone(win.earliest_recoverable_at)
        # Each area on its own could be ready at t=1 (travel distance 1).
        for area_cov in win.areas:
            self.assertEqual(area_cov.earliest_recoverable_at, 1)

    def test_multiple_required_positions_share_one_part_pool(self) -> None:
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000), part("SP-2", "depot", lifetime=1000)),
            receipts=(),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(area("area-north", "north", required=2, radius=2.0),),
            windows=(window("night", 1, 100, ("area-north",)),),
            qualifications=(qualification("depot"),),
        )
        win = verify(sc).window("night")
        self.assertTrue(win.covered)
        self.assertEqual(
            sorted(a.part_id for a in win.area("area-north").assigned),
            ["SP-1", "SP-2"],
        )

    def test_area_needing_three_parts_with_two_available_is_short_one(self) -> None:
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000), part("SP-2", "depot", lifetime=1000)),
            receipts=(),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(area("area-north", "north", required=3, radius=2.0),),
            windows=(window("night", 1, 100, ("area-north",)),),
            qualifications=(qualification("depot"),),
        )
        coverage = verify(sc).window("night").area("area-north")
        self.assertEqual(coverage.covered, 2)
        self.assertEqual(coverage.shortfall, 1)
        self.assertEqual(coverage.missing_positions, (2,))
        self.assertIsNone(coverage.earliest_recoverable_at)


class WindowReuseTests(unittest.TestCase):
    """Windows are independent snapshots; a shared part may serve both."""

    def _scenario(self) -> Scenario:
        return Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
            ),
            parts=(part("SP-1", "north", lifetime=1000),),
            receipts=(),
            borrow_links=(),
            areas=(area("area-north", "north"),),
            windows=(
                window("day", 0, 10, ("area-north",)),
                window("night", 20, 30, ("area-north",)),
            ),
            qualifications=(),
        )

    def test_same_part_can_serve_disjoint_windows(self) -> None:
        report = verify(self._scenario())
        self.assertTrue(report.fully_covered)

    def test_overlapping_windows_are_separate_readiness_checks(self) -> None:
        sc = Scenario(
            sites=(site("north", "north"),),
            parts=(part("SP-1", "north", lifetime=1000),),
            receipts=(),
            borrow_links=(),
            areas=(area("area-north", "north"),),
            windows=(
                window("a", 0, 10, ("area-north",)),
                window("b", 5, 15, ("area-north",)),
            ),
            qualifications=(),
        )
        report = verify(sc)
        self.assertTrue(report.window("a").covered)
        self.assertTrue(report.window("b").covered)

    def test_duplicate_window_ids_rejected(self) -> None:
        from spareparts_duty import ScenarioError

        sc = Scenario(
            sites=(site("north", "north"),),
            parts=(),
            receipts=(),
            borrow_links=(),
            areas=(area("area-north", "north"),),
            windows=(
                window("dup", 0, 10, ("area-north",)),
                window("dup", 20, 30, ("area-north",)),
            ),
            qualifications=(),
        )
        with self.assertRaises(ScenarioError) as ctx:
            verify(sc)
        self.assertIn("duplicate window id", str(ctx.exception))


class TransitSharedLedgerTests(unittest.TestCase):
    def test_transit_part_is_claimed_by_both_ledgers_but_trusted_by_neither(self) -> None:
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
                site("south", "south", y=-1.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000),),
            receipts=(receipt("R1", "SP-1", "depot", "north", 10, 20, ack=11),),
            borrow_links=(BorrowLink("depot", "north"), BorrowLink("depot", "south")),
            areas=(
                area("area-north", "north", radius=2.0),
                area("area-south", "south", radius=2.0),
            ),
            windows=(window("w", 12, 19, ("area-north", "area-south")),),
            qualifications=(qualification("depot"),),
        )
        claims = ledger_claims_at(sc, 12)
        self.assertEqual(
            sorted(claims["depot"]), [{"part_id": "SP-1", "state": "sent", "owner": "depot"}]
        )
        self.assertEqual(
            sorted(claims["north"]), [{"part_id": "SP-1", "state": "received", "owner": "depot"}]
        )
        self.assertEqual(parts_on_hand_at(sc, 12), {"depot": [], "north": [], "south": []})
        report = verify(sc)
        self.assertFalse(report.fully_covered)
        # The destination cannot use the part while it is still in transit.
        self.assertNotEqual(report.window("w").earliest_recoverable_at, 12)

    def test_shared_part_available_after_handover_but_only_once(self) -> None:
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
                site("south", "south", y=-1.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000),),
            receipts=(receipt("R1", "SP-1", "depot", "north", 5, 10),),
            borrow_links=(BorrowLink("depot", "north"), BorrowLink("depot", "south")),
            areas=(
                area("area-north", "north", radius=2.0),
                area("area-south", "south", radius=2.0),
            ),
            windows=(window("w", 10, 100, ("area-north", "area-south")),),
            qualifications=(qualification("north"),),
        )
        report = verify(sc)
        win = report.window("w")
        # After hand-over the part is at north; north can use it locally.
        self.assertEqual(win.area("area-north").covered, 1)
        self.assertEqual(win.area("area-south").covered, 0)
        # South's only hope is a loan from north, but no north->south link exists.
        south_reasons = {
            e.reason for e in win.area("area-south").excluded
        }
        self.assertTrue(
            south_reasons & {results.REASON_NO_BORROW_LINK, results.REASON_OUT_OF_RADIUS},
            south_reasons,
        )


if __name__ == "__main__":
    unittest.main()
