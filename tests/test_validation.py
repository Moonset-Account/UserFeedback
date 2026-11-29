"""Scenario validation: precise, ordered error messages."""

from __future__ import annotations

import unittest

from spareparts_duty import (
    BorrowLink,
    Part,
    Qualification,
    Scenario,
    ScenarioError,
    ServiceArea,
    ServiceWindow,
    TransferReceipt,
    validate,
)

from fixtures import area, part, qualification, receipt, scenario, site, window


class ModelFieldTests(unittest.TestCase):
    def test_part_requires_positive_lifetime(self) -> None:
        with self.assertRaises(ValueError):
            Part(part_id="P", home_site="D", commissioned_at=0, lifetime_hours=0)

    def test_part_requires_home_site(self) -> None:
        with self.assertRaises(ValueError):
            Part(part_id="P", home_site="", commissioned_at=0, lifetime_hours=1)

    def test_window_requires_end_after_start(self) -> None:
        with self.assertRaises(ValueError):
            ServiceWindow(window_id="w", start=10, end=10, area_ids=("a",))

    def test_window_rejects_duplicate_areas(self) -> None:
        with self.assertRaises(ValueError):
            ServiceWindow(window_id="w", start=0, end=10, area_ids=("a", "a"))

    def test_window_requires_an_area(self) -> None:
        with self.assertRaises(ValueError):
            ServiceWindow(window_id="w", start=0, end=10, area_ids=())

    def test_receipt_requires_effective_after_departure(self) -> None:
        with self.assertRaises(ValueError):
            TransferReceipt("R", "P", "A", "B", departed_at=5, effective_at=5)

    def test_receipt_rejects_same_endpoint(self) -> None:
        with self.assertRaises(ValueError):
            TransferReceipt("R", "P", "A", "A", departed_at=1, effective_at=5)

    def test_borrow_link_rejects_self_loan(self) -> None:
        with self.assertRaises(ValueError):
            BorrowLink(lender="A", borrower="A")

    def test_borrow_link_rejects_negative_cap(self) -> None:
        with self.assertRaises(ValueError):
            BorrowLink(lender="A", borrower="B", max_lead_time=-1)

    def test_area_rejects_negative_values(self) -> None:
        with self.assertRaises(ValueError):
            ServiceArea("a", "s", required_parts=-1, support_radius=1.0)
        with self.assertRaises(ValueError):
            ServiceArea("a", "s", required_parts=1, support_radius=-0.5)
        with self.assertRaises(ValueError):
            ServiceArea("a", "s", required_parts=1, support_radius=1.0, preparation_lead=-1)

    def test_qualification_requires_non_negative_inspection(self) -> None:
        with self.assertRaises(ValueError):
            Qualification("s", "c", inspection_hours=-1)

    def test_transport_speed_must_be_positive(self) -> None:
        with self.assertRaises(ValueError):
            scenario(transport_speed=0)

    def test_borrow_link_permits_both_directions(self) -> None:
        link = BorrowLink("A", "B")
        self.assertTrue(link.permits("A", "B"))
        self.assertTrue(link.permits("B", "A"))
        self.assertFalse(link.permits("A", "C"))

    def test_one_way_borrow_link_is_directional(self) -> None:
        link = BorrowLink("A", "B", one_way=True)
        self.assertTrue(link.permits("A", "B"))
        self.assertFalse(link.permits("B", "A"))


class ValidationTests(unittest.TestCase):
    def test_valid_scenario_passes(self) -> None:
        validate(scenario())

    def test_duplicate_site_ids(self) -> None:
        sc = scenario(sites=(site("a", "r"), site("a", "r2")))
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("duplicate site id", str(ctx.exception))

    def test_duplicate_part_ids(self) -> None:
        sc = scenario(
            sites=(site("depot", "central", depot=True),),
            parts=(part("P", "depot"), part("P", "depot")),
            borrow_links=(),
            areas=(area("a", "depot"),),
            windows=(window("w", 0, 1, ("a",)),),
        )
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("duplicate part id", str(ctx.exception))

    def test_unknown_home_site(self) -> None:
        sc = scenario(parts=(part("P", "nowhere"),))
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("unknown home site", str(ctx.exception))

    def test_unknown_area_in_window(self) -> None:
        sc = scenario(windows=(window("w", 0, 5, ("ghost",)),))
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("unknown area", str(ctx.exception))

    def test_unknown_area_site(self) -> None:
        sc = scenario(areas=(area("a", "nowhere"),))
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("unknown site", str(ctx.exception))

    def test_unknown_borrow_endpoint(self) -> None:
        sc = scenario(borrow_links=(BorrowLink("depot", "nowhere"),))
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("unknown site", str(ctx.exception))

    def test_unknown_qualification_site(self) -> None:
        sc = scenario(qualifications=(qualification("nowhere"),))
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("unknown site", str(ctx.exception))

    def test_broken_transfer_chain(self) -> None:
        # Part lives at depot; a receipt claims it departs from north.
        sc = scenario(
            sites=(site("depot", "central", depot=True), site("north", "north")),
            parts=(part("P", "depot"),),
            receipts=(receipt("R1", "P", "north", "depot", 1, 5),),
            borrow_links=(),
            areas=(area("a", "depot"),),
            windows=(window("w", 0, 1, ("a",)),),
            qualifications=(),
        )
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("does not match current owner", str(ctx.exception))

    def test_overlapping_receipts_rejected(self) -> None:
        sc = scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north"),
                site("south", "south"),
            ),
            parts=(part("P", "depot"),),
            receipts=(
                receipt("R1", "P", "depot", "north", 1, 10),
                receipt("R2", "P", "north", "south", 5, 20),
            ),
            borrow_links=(),
            areas=(area("a", "depot"),),
            windows=(window("w", 0, 1, ("a",)),),
            qualifications=(),
        )
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("before the previous hand-over is effective", str(ctx.exception))

    def test_receipt_before_commissioning_rejected(self) -> None:
        sc = scenario(
            parts=(part("SP-1", "depot", commissioned=50),),
            receipts=(receipt("R1", "SP-1", "depot", "north", 10, 20),),
        )
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("before the part is commissioned", str(ctx.exception))

    def test_destination_ack_after_effective_rejected(self) -> None:
        sc = scenario(
            receipts=(receipt("R1", "SP-1", "depot", "north", 1, 5, ack=9),),
        )
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("cannot be after effective_at", str(ctx.exception))

    def test_unknown_part_in_receipt(self) -> None:
        sc = scenario(receipts=(receipt("R1", "ghost", "depot", "north", 1, 5),))
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        self.assertIn("unknown part", str(ctx.exception))

    def test_multiple_problems_are_reported_together(self) -> None:
        sc = scenario(
            sites=(site("a", "r"), site("a", "r2")),
            parts=(part("P", "nowhere"),),
            areas=(area("x", "nowhere"),),
            windows=(window("w", 0, 1, ("ghost",)),),
        )
        with self.assertRaises(ScenarioError) as ctx:
            validate(sc)
        message = str(ctx.exception)
        self.assertIn("duplicate site id", message)
        self.assertIn("unknown home site", message)
        self.assertIn("unknown site", message)
        self.assertIn("unknown area", message)


if __name__ == "__main__":
    unittest.main()
