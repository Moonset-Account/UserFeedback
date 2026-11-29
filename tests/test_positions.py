"""Position and transit-availability rules."""

from __future__ import annotations

import unittest

from spareparts_duty import parts_on_hand_at
from spareparts_duty.engine import availability_intervals
from spareparts_duty.positions import position_at

from fixtures import part, receipt, scenario, site


class PositionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.part = part("SP-1", "depot", commissioned=0, lifetime=100)
        self.receipts = (receipt("R1", "SP-1", "depot", "north", 10, 20),)

    def test_home_before_departure(self) -> None:
        pos = position_at(self.part, self.receipts, 5)
        self.assertEqual(pos.state, "home")
        self.assertEqual(pos.location, "depot")
        self.assertEqual(pos.owner, "depot")
        self.assertEqual(pos.immediately_available_at, ("depot",))

    def test_in_transit_is_available_nowhere_but_owned_by_origin(self) -> None:
        for moment in (10, 15, 19):
            pos = position_at(self.part, self.receipts, moment)
            self.assertEqual(pos.state, "in_transit", moment)
            self.assertIsNone(pos.location)
            self.assertEqual(pos.owner, "depot")
            self.assertEqual(pos.immediately_available_at, ())

    def test_arrival(self) -> None:
        pos = position_at(self.part, self.receipts, 20)
        self.assertEqual(pos.state, "transferred")
        self.assertEqual(pos.location, "north")
        self.assertEqual(pos.owner, "north")
        self.assertEqual(pos.immediately_available_at, ("north",))

    def test_chained_transfers(self) -> None:
        receipts = (
            receipt("R1", "SP-1", "depot", "north", 10, 20),
            receipt("R2", "SP-1", "north", "south", 30, 40),
        )
        self.assertEqual(position_at(self.part, receipts, 25).location, "north")
        self.assertEqual(position_at(self.part, receipts, 35).state, "in_transit")
        self.assertEqual(position_at(self.part, receipts, 40).location, "south")

    def test_ledger_never_shows_in_transit_as_available(self) -> None:
        sc = scenario(
            receipts=self.receipts,
            windows=(),
            areas=(),
            parts=(self.part,),
        )
        for moment in (10, 15, 19):
            on_hand = parts_on_hand_at(sc, moment)
            self.assertNotIn("SP-1", on_hand["depot"], moment)
            self.assertNotIn("SP-1", on_hand["north"], moment)


class AvailabilityIntervalTests(unittest.TestCase):
    def test_intervals_exclude_transit_gap(self) -> None:
        p = part("SP-1", "depot", commissioned=0, lifetime=100)
        receipts = (receipt("R1", "SP-1", "depot", "north", 10, 20),)
        spans = availability_intervals(p, receipts)
        self.assertEqual(
            [(s.site_id, s.start, s.end) for s in spans],
            [("depot", 0, 10), ("north", 20, 100)],
        )

    def test_intervals_clip_to_commissioning(self) -> None:
        p = part("SP-1", "depot", commissioned=5, lifetime=10)
        spans = availability_intervals(p, ())
        self.assertEqual([(s.site_id, s.start, s.end) for s in spans],
                         [("depot", 5, 15)])

    def test_overlapping_transit_yields_no_span(self) -> None:
        # A part whose entire life is spent in transit has no stationed span.
        p = part("SP-1", "depot", commissioned=0, lifetime=15)
        receipts = (receipt("R1", "SP-1", "depot", "north", 0, 15),)
        self.assertEqual(availability_intervals(p, receipts), ())


if __name__ == "__main__":
    unittest.main()
