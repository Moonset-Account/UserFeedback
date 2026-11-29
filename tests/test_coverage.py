"""Coverage semantics for a single window."""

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


class LocalCoverageTests(unittest.TestCase):
    def test_part_stationed_at_area_covers_at_window_start(self) -> None:
        sc = scenario(
            sites=(site("north", "north"),),
            parts=(part("SP-1", "north"),),
            borrow_links=(),
            areas=(area("area-north", "north"),),
            windows=(window("w", 0, 10, ("area-north",)),),
            qualifications=(),
        )
        report = verify(sc)
        self.assertTrue(report.fully_covered)
        assigned = report.window("w").area("area-north").assigned
        self.assertEqual([a.part_id for a in assigned], ["SP-1"])
        self.assertEqual(assigned[0].supplier, "north")
        self.assertFalse(assigned[0].via_borrow)
        self.assertEqual(assigned[0].ready_at, 0)

    def test_window_covered_by_part_arriving_later_has_later_recovery(self) -> None:
        sc = scenario(
            sites=(site("depot", "central", depot=True), site("north", "north")),
            parts=(part("SP-1", "depot"),),
            receipts=(receipt("R1", "SP-1", "depot", "north", 5, 15),),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(area("area-north", "north"),),
            windows=(window("w", 10, 30, ("area-north",)),),
            qualifications=(qualification("depot"),),
        )
        report = verify(sc)
        self.assertFalse(report.fully_covered)
        win = report.window("w")
        self.assertEqual(win.earliest_recoverable_at, 15)
        self.assertEqual(win.area("area-north").covered, 0)

    def test_part_that_departs_before_window_end_is_not_counted(self) -> None:
        sc = scenario(
            sites=(site("depot", "central", depot=True), site("north", "north")),
            parts=(part("SP-1", "depot"),),
            receipts=(receipt("R1", "SP-1", "depot", "north", 20, 30),),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(area("area-north", "north"),),
            windows=(window("w", 0, 25, ("area-north",)),),
            qualifications=(qualification("depot"),),
        )
        report = verify(sc)
        self.assertFalse(report.fully_covered)
        # The nearest depot span ends at 20, before the window ends at 25.
        reasons = {e.reason for e in report.window("w").area("area-north").excluded}
        self.assertIn(results.REASON_LEAVES_BEFORE_WINDOW_END, reasons)


class BorrowCoverageTests(unittest.TestCase):
    def _base(self, **overrides):
        values = dict(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=3.0),
            ),
            parts=(part("SP-1", "depot"),),
            receipts=(),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(area("area-north", "north", radius=5.0, preparation=2),),
            windows=(window("w", 10, 100, ("area-north",)),),
            qualifications=(qualification("depot", inspection=1),),
        )
        values.update(overrides)
        return Scenario(**values)

    def test_borrowed_part_ready_after_travel_preparation_inspection(self) -> None:
        report = verify(self._base())
        self.assertTrue(report.fully_covered)
        assigned = report.window("w").area("area-north").assigned[0]
        self.assertTrue(assigned.via_borrow)
        # distance 3 => travel 3h, + preparation 2h, + inspection 1h = 6h
        self.assertEqual(assigned.lead_time, 6)
        self.assertEqual(assigned.ready_at, 6)

    def test_out_of_radius_is_explained(self) -> None:
        sc = self._base(
            areas=(area("area-north", "north", radius=2.0),)
        )
        report = verify(sc)
        self.assertFalse(report.fully_covered)
        excluded = report.window("w").area("area-north").excluded
        self.assertEqual([e.reason for e in excluded], [results.REASON_OUT_OF_RADIUS])
        self.assertIn("beyond the support radius", excluded[0].detail)

    def test_missing_borrow_link_is_explained(self) -> None:
        sc = self._base(borrow_links=())
        report = verify(sc)
        excluded = report.window("w").area("area-north").excluded
        self.assertEqual([e.reason for e in excluded], [results.REASON_NO_BORROW_LINK])

    def test_one_way_borrow_link_is_directional(self) -> None:
        # Link permits north -> depot only, so depot -> north is not allowed.
        sc = self._base(
            borrow_links=(BorrowLink("north", "depot", one_way=True),)
        )
        excluded = verify(sc).window("w").area("area-north").excluded
        self.assertEqual([e.reason for e in excluded], [results.REASON_NO_BORROW_LINK])

    def test_reverse_direction_of_one_way_link_is_allowed(self) -> None:
        sc = self._base(
            sites=(site("north", "north"), site("depot", "central", depot=True)),
            parts=(part("SP-1", "north"),),
            borrow_links=(BorrowLink("north", "depot", one_way=True),),
            areas=(area("area-depot", "depot", radius=5.0),),
            windows=(window("w", 10, 100, ("area-depot",)),),
            qualifications=(qualification("north"),),
        )
        report = verify(sc)
        self.assertTrue(report.fully_covered)
        self.assertEqual(
            report.window("w").area("area-depot").assigned[0].supplier, "north"
        )

    def test_missing_qualification_is_explained(self) -> None:
        sc = self._base(qualifications=())
        excluded = verify(sc).window("w").area("area-north").excluded
        self.assertEqual([e.reason for e in excluded], [results.REASON_NO_QUALIFICATION])

    def test_qualification_for_other_class_does_not_help(self) -> None:
        sc = self._base(
            qualifications=(qualification("depot", part_class="cryo"),)
        )
        excluded = verify(sc).window("w").area("area-north").excluded
        self.assertEqual([e.reason for e in excluded], [results.REASON_NO_QUALIFICATION])

    def test_borrow_lead_cap_is_enforced(self) -> None:
        sc = self._base(
            borrow_links=(BorrowLink("depot", "north", max_lead_time=5),)
        )
        report = verify(sc)
        self.assertFalse(report.fully_covered)
        excluded = report.window("w").area("area-north").excluded
        self.assertEqual([e.reason for e in excluded], [results.REASON_NOT_READY_IN_TIME])
        self.assertIn("borrow cap", excluded[0].detail)

    def test_preparation_lead_makes_area_late_but_gives_recovery_instant(self) -> None:
        sc = self._base(
            areas=(area("area-north", "north", radius=5.0, preparation=2),),
            windows=(window("w", 4, 100, ("area-north",)),),
        )
        report = verify(sc)
        win = report.window("w")
        self.assertFalse(win.covered)
        self.assertEqual(win.earliest_recoverable_at, 6)
        coverage = win.area("area-north")
        self.assertEqual(coverage.shortfall, 1)
        self.assertEqual(coverage.excluded[0].earliest_ready, 6)
        self.assertEqual(coverage.earliest_recoverable_at, 6)

    def test_window_start_at_exact_ready_time_is_covered(self) -> None:
        sc = self._base(
            areas=(area("area-north", "north", radius=5.0, preparation=2),),
            windows=(window("w", 6, 100, ("area-north",)),),
        )
        self.assertTrue(verify(sc).fully_covered)


class ShelfLifeTests(unittest.TestCase):
    def test_part_expiring_before_window_end_is_excluded(self) -> None:
        sc = scenario(
            sites=(site("north", "north"),),
            parts=(part("SP-1", "north", commissioned=0, lifetime=19),),
            borrow_links=(),
            areas=(area("area-north", "north"),),
            windows=(window("w", 5, 20, ("area-north",)),),
            qualifications=(),
        )
        report = verify(sc)
        self.assertFalse(report.fully_covered)
        excluded = report.window("w").area("area-north").excluded
        self.assertEqual(
            [e.reason for e in excluded], [results.REASON_EXPIRES_BEFORE_WINDOW_END]
        )

    def test_part_expiring_exactly_at_window_end_is_covered(self) -> None:
        sc = scenario(
            sites=(site("north", "north"),),
            parts=(part("SP-1", "north", commissioned=0, lifetime=20),),
            borrow_links=(),
            areas=(area("area-north", "north"),),
            windows=(window("w", 5, 20, ("area-north",)),),
            qualifications=(),
        )
        self.assertTrue(verify(sc).fully_covered)

    def test_lifetime_starting_after_window_start_is_reported(self) -> None:
        # The part is certified only from t=30; window starts at 5, ends at 40.
        sc = scenario(
            sites=(site("north", "north"),),
            parts=(part("SP-1", "north", commissioned=30, lifetime=100),),
            borrow_links=(),
            areas=(area("area-north", "north"),),
            windows=(window("w", 5, 40, ("area-north",)),),
            qualifications=(),
        )
        report = verify(sc)
        self.assertFalse(report.fully_covered)
        self.assertEqual(report.window("w").earliest_recoverable_at, 30)


class TransitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sc = scenario(
            sites=(
                site("depot", "central", depot=True),
                site("north", "north", y=1.0),
            ),
            parts=(part("SP-1", "depot", lifetime=1000),),
            receipts=(
                receipt("R1", "SP-1", "depot", "north", 10, 20, ack=12),
            ),
            borrow_links=(BorrowLink("depot", "north"),),
            areas=(
                area("area-north", "north", radius=2.0),
                area("area-depot", "depot", radius=2.0),
            ),
            windows=(
                window("mid", 12, 15, ("area-north",)),
                window("after", 20, 30, ("area-north",)),
            ),
            qualifications=(qualification("depot"),),
        )

    def test_in_transit_part_covers_neither_end(self) -> None:
        report = verify(self.sc)
        self.assertFalse(report.window("mid").covered)
        # At the destination the part is not there yet, despite the ack.
        self.assertNotEqual(report.window("mid").earliest_recoverable_at, 12)

    def test_destination_ack_does_not_grant_early_availability(self) -> None:
        from spareparts_duty import ledger_claims_at, parts_on_hand_at

        claims = ledger_claims_at(self.sc, 12)
        self.assertEqual(claims["depot"], [{"part_id": "SP-1", "state": "sent", "owner": "depot"}])
        self.assertEqual(claims["north"], [{"part_id": "SP-1", "state": "received", "owner": "depot"}])
        self.assertEqual(parts_on_hand_at(self.sc, 12), {"depot": [], "north": []})

    def test_part_available_after_effective_handover(self) -> None:
        report = verify(self.sc)
        self.assertTrue(report.window("after").covered)
        self.assertEqual(
            report.window("after").area("area-north").assigned[0].supplier, "north"
        )

    def test_origin_keeps_ownership_but_loses_availability(self) -> None:
        from spareparts_duty import parts_on_hand_at
        from spareparts_duty.positions import position_at

        receipt_obj = self.sc.receipts[0]
        pos = position_at(self.sc.parts[0], (receipt_obj,), 15)
        self.assertEqual(pos.owner, "depot")
        self.assertEqual(parts_on_hand_at(self.sc, 15)["depot"], [])


class ReportTests(unittest.TestCase):
    def test_format_report_names_reasons(self) -> None:
        sc = scenario(
            sites=(site("depot", "central", depot=True), site("north", "north", y=3.0)),
            parts=(part("SP-1", "depot"),),
            borrow_links=(),
            areas=(area("area-north", "north"),),
            windows=(window("w", 0, 10, ("area-north",)),),
            qualifications=(qualification("depot"),),
        )
        text = format_report(verify(sc))
        self.assertIn("SHORT", text)
        self.assertIn("no_borrow_link", text)
        self.assertIn("area-north", text)

    def test_zero_requirement_is_noted(self) -> None:
        sc = scenario(
            areas=(area("area-north", "north", required=0),),
            windows=(window("w", 0, 10, ("area-north",)),),
        )
        report = verify(sc)
        self.assertTrue(report.fully_covered)
        self.assertTrue(any("requires no parts" in note for note in report.notes))


if __name__ == "__main__":
    unittest.main()
