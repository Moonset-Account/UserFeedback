"""Mutual aid between service areas and multi-hop transfers."""

from __future__ import annotations

import unittest

from spareparts_duty import BorrowLink, Scenario, verify
from spareparts_duty import results

from fixtures import area, part, qualification, receipt, site, window


class MutualAidTests(unittest.TestCase):
    def test_area_can_borrow_from_another_area(self) -> None:
        sc = Scenario(
            sites=(
                site("north", "north", x=0.0, y=0.0),
                site("south", "south", x=0.0, y=2.0),
            ),
            parts=(part("SP-1", "north", lifetime=1000),),
            receipts=(),
            borrow_links=(BorrowLink("north", "south"),),
            areas=(area("area-south", "south", radius=3.0),),
            windows=(window("w", 2, 10, ("area-south",)),),
            qualifications=(qualification("north"),),
        )
        coverage = verify(sc).window("w").area("area-south")
        self.assertEqual(coverage.covered, 1)
        self.assertTrue(coverage.assigned[0].via_borrow)
        self.assertEqual(coverage.assigned[0].supplier, "north")
        self.assertEqual(coverage.assigned[0].lead_time, 2)

    def test_mutual_aid_cannot_double_count_the_only_spare(self) -> None:
        sc = Scenario(
            sites=(
                site("north", "north", x=0.0, y=0.0),
                site("south", "south", x=0.0, y=2.0),
            ),
            parts=(part("SP-1", "north", lifetime=1000),),
            receipts=(),
            borrow_links=(BorrowLink("north", "south"),),
            areas=(
                area("area-north", "north", radius=0.0),
                area("area-south", "south", radius=3.0),
            ),
            windows=(window("w", 2, 10, ("area-north", "area-south")),),
            qualifications=(qualification("north"),),
        )
        win = verify(sc).window("w")
        self.assertEqual(win.total_covered, 1)
        self.assertEqual(win.shortfall, 1)

    def test_mutual_aid_respects_preparation_lead(self) -> None:
        sc = Scenario(
            sites=(
                site("north", "north", x=0.0, y=0.0),
                site("south", "south", x=0.0, y=2.0),
            ),
            parts=(part("SP-1", "north", lifetime=1000),),
            receipts=(),
            borrow_links=(BorrowLink("north", "south"),),
            areas=(area("area-south", "south", radius=3.0, preparation=3),),
            windows=(window("w", 1, 10, ("area-south",)),),
            qualifications=(qualification("north"),),
        )
        win = verify(sc).window("w")
        self.assertFalse(win.covered)
        self.assertEqual(win.earliest_recoverable_at, 5)

    def test_borrow_from_area_requires_that_area_to_hold_qualification(self) -> None:
        sc = Scenario(
            sites=(
                site("north", "north", x=0.0, y=0.0),
                site("south", "south", x=0.0, y=2.0),
            ),
            parts=(part("SP-1", "north", part_class="cryo", lifetime=1000),),
            receipts=(),
            borrow_links=(BorrowLink("north", "south"),),
            areas=(area("area-south", "south", radius=3.0),),
            windows=(window("w", 2, 10, ("area-south",)),),
            qualifications=(qualification("north", part_class="rotor"),),
        )
        coverage = verify(sc).window("w").area("area-south")
        self.assertEqual(coverage.covered, 0)
        self.assertEqual(
            [e.reason for e in coverage.excluded], [results.REASON_NO_QUALIFICATION]
        )


class MultiHopTests(unittest.TestCase):
    def test_part_arriving_via_two_hops_covers_second_destination(self) -> None:
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", x=0.0, y=1.0),
                site("south", "south", x=0.0, y=3.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000),),
            receipts=(
                receipt("R1", "SP-1", "depot", "north", 1, 4),
                receipt("R2", "SP-1", "north", "south", 6, 9),
            ),
            borrow_links=(),
            areas=(area("area-south", "south", radius=0.0),),
            windows=(window("w", 9, 30, ("area-south",)),),
            qualifications=(),
        )
        coverage = verify(sc).window("w").area("area-south")
        self.assertEqual(coverage.covered, 1)
        self.assertFalse(coverage.assigned[0].via_borrow)
        self.assertEqual(coverage.assigned[0].ready_at, 9)

    def test_mid_hop_transit_leaves_both_ends_empty(self) -> None:
        sc = Scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", x=0.0, y=1.0),
                site("south", "south", x=0.0, y=3.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000),),
            receipts=(
                receipt("R1", "SP-1", "depot", "north", 1, 4),
                receipt("R2", "SP-1", "north", "south", 6, 9),
            ),
            borrow_links=(BorrowLink("north", "south"),),
            areas=(
                area("area-north", "north", radius=0.0),
                area("area-south", "south", radius=0.0),
            ),
            # Between 6 and 9 the part is in transit from north to south.
            windows=(window("w", 6, 8, ("area-north", "area-south")),),
            qualifications=(qualification("north"),),
        )
        win = verify(sc).window("w")
        self.assertEqual(win.total_covered, 0)
        # The part only arrives at south at 9, after this window has ended at 8,
        # so there is no instant inside the window that can cover it.
        self.assertIsNone(win.earliest_recoverable_at)
        # A later window that starts once the part is stationed at south is fine.
        sc_later = Scenario(
            sites=sc.sites,
            parts=sc.parts,
            receipts=sc.receipts,
            borrow_links=sc.borrow_links,
            areas=sc.areas,
            windows=(window("later", 9, 30, ("area-south",)),),
            qualifications=(qualification("north"),),
        )
        later = verify(sc_later).window("later")
        self.assertTrue(later.covered)
        self.assertEqual(later.earliest_recoverable_at, 9)


if __name__ == "__main__":
    unittest.main()
