"""Boundary cases for recovery instants and intra-window transfers."""

from __future__ import annotations

import unittest

from spareparts_duty import (
    BorrowLink,
    Scenario,
    format_report,
    verify,
)
from spareparts_duty import results

from fixtures import area, part, qualification, receipt, scenario, site, window


class RecoveryTimingTests(unittest.TestCase):
    def test_borrow_delivered_exactly_at_window_end_is_not_covered(self) -> None:
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=2.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000),),
            receipts=(),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(area("area-north", "north", radius=5.0),),
            # travel 2h => ready at 2, window ends exactly at 2
            windows=(window("w", 0, 2, ("area-north",)),),
            qualifications=(qualification("depot"),),
        )
        coverage = verify(sc).window("w").area("area-north")
        self.assertEqual(coverage.covered, 0)
        self.assertEqual([e.reason for e in coverage.excluded],
                         [results.REASON_NOT_READY_IN_TIME])

    def test_borrow_delivered_one_hour_before_end_is_covered(self) -> None:
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=2.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000),),
            receipts=(),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(area("area-north", "north", radius=5.0),),
            # travel 2h => ready at 2, so window [2, 3) starts exactly on time
            windows=(window("w", 2, 3, ("area-north",)),),
            qualifications=(qualification("depot"),),
        )
        self.assertTrue(verify(sc).fully_covered)

    def test_joint_recovery_is_the_slowest_area(self) -> None:
        # North is 1 away, south is 4 away; both need a spare.
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
                site("south", "south", y=4.0),
            ),
            parts=(
                part("SP-1", "depot", lifetime=1000),
                part("SP-2", "depot", lifetime=1000),
            ),
            receipts=(),
            borrow_links=(BorrowLink("depot", "north"), BorrowLink("depot", "south")),
            areas=(
                area("area-north", "north", radius=5.0),
                area("area-south", "south", radius=5.0),
            ),
            windows=(window("w", 0, 20, ("area-north", "area-south")),),
            qualifications=(qualification("depot"),),
        )
        win = verify(sc).window("w")
        self.assertFalse(win.covered)
        self.assertEqual(win.earliest_recoverable_at, 4)

    def test_future_arrival_gives_recovery_not_coverage(self) -> None:
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000),),
            receipts=(receipt("R1", "SP-1", "depot", "north", 2, 6),),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(area("area-north", "north", radius=5.0),),
            windows=(window("w", 0, 20, ("area-north",)),),
            qualifications=(qualification("depot"),),
        )
        win = verify(sc).window("w")
        self.assertEqual(win.total_covered, 0)
        # At t=6 the part is stationed at north and covers locally.
        self.assertEqual(win.earliest_recoverable_at, 6)

    def test_part_departing_mid_window_but_arriving_at_area_later(self) -> None:
        # Depot -> north departs at 4, arrives at 8. Window [5, 20).
        # At window start the depot span ends at 4 (before start) so no route
        # from the depot; at 8 the north span begins, giving recovery at 8.
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000),),
            receipts=(receipt("R1", "SP-1", "depot", "north", 4, 8),),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(area("area-north", "north", radius=5.0),),
            windows=(window("w", 5, 20, ("area-north",)),),
            qualifications=(qualification("depot"),),
        )
        win = verify(sc).window("w")
        self.assertFalse(win.covered)
        self.assertEqual(win.earliest_recoverable_at, 8)
        reasons = {e.reason for e in win.area("area-north").excluded}
        self.assertEqual(reasons, {results.REASON_NOT_READY_IN_TIME})

    def test_part_that_never_returns_has_no_recovery(self) -> None:
        # The only spare leaves before the window and expires soon after.
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
            ),
            parts=(part("SP-1", "depot", commissioned=0, lifetime=30),),
            receipts=(receipt("R1", "SP-1", "depot", "north", 2, 25),),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(area("area-north", "north", radius=5.0),),
            windows=(window("w", 5, 40, ("area-north",)),),
            qualifications=(qualification("depot"),),
        )
        win = verify(sc).window("w")
        self.assertIsNone(win.earliest_recoverable_at)
        self.assertFalse(win.covered)


class DeterminismTests(unittest.TestCase):
    def test_repeated_verification_is_identical(self) -> None:
        sc = scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
                site("south", "south", y=-1.0),
            ),
            parts=(
                part("SP-1", "depot"),
                part("SP-2", "depot"),
                part("SP-3", "north"),
            ),
            borrow_links=(BorrowLink("depot", "north"), BorrowLink("depot", "south")),
            areas=(
                area("area-north", "north", required=2, radius=3.0),
                area("area-south", "south", required=1, radius=3.0),
            ),
            windows=(window("w", 5, 30, ("area-north", "area-south")),),
            qualifications=(qualification("depot"),),
        )
        first = verify(sc)
        for _ in range(5):
            self.assertEqual(verify(sc), first)
        self.assertEqual(format_report(first), format_report(verify(sc)))

    def test_assignment_order_is_sorted(self) -> None:
        sc = scenario(
            sites=(site("north", "north"),),
            parts=(part("SP-2", "north"), part("SP-1", "north")),
            borrow_links=(),
            areas=(area("area-north", "north", required=2),),
            windows=(window("w", 0, 10, ("area-north",)),),
            qualifications=(),
        )
        assigned = verify(sc).window("w").area("area-north").assigned
        self.assertEqual([a.part_id for a in assigned], ["SP-1", "SP-2"])


if __name__ == "__main__":
    unittest.main()
