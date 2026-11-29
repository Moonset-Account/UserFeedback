"""Randomised invariant checks and an exhaustive cross-check of coverage.

These tests build small synthetic scenarios, then compare the engine against a
brute-force feasibility search.  The brute force is deliberately naive: it
enumerates every injective assignment of parts to required positions.  That is
only tractable for tiny inputs, which is exactly what the generator produces.
"""

from __future__ import annotations

import itertools
import random
import unittest

from spareparts_duty import (
    BorrowLink,
    Part,
    Qualification,
    Scenario,
    ServiceArea,
    ServiceWindow,
    Site,
    TransferReceipt,
    independent_coverage,
    ledger_claims_at,
    parts_on_hand_at,
    verify,
)
from spareparts_duty.engine import (
    _evaluate_part_for_area,
    availability_intervals,
    distance_between,
    travel_hours,
)


SITES = (
    Site("D", "central", x=0.0, y=0.0, is_depot=True),
    Site("N", "north", x=0.0, y=2.0),
    Site("S", "south", x=2.0, y=0.0),
    Site("E", "east", x=4.0, y=0.0),
)


def random_scenario(rng: random.Random) -> Scenario:
    parts: list[Part] = []
    receipts: list[TransferReceipt] = []
    lifetime = rng.choice([30, 60, 120])
    commissioned = rng.choice([0, 0, 5])
    for index in range(rng.randint(1, 3)):
        part_id = f"P{index}"
        home = rng.choice(["D", "N", "S"])
        part = Part(
            part_id=part_id,
            home_site=home,
            commissioned_at=commissioned,
            lifetime_hours=lifetime,
        )
        parts.append(part)
        if rng.random() < 0.4:
            destination = rng.choice([s.site_id for s in SITES if s.site_id != home])
            departed = commissioned + rng.choice([0, 5, 10])
            effective = departed + rng.choice([1, 5, 10])
            receipts.append(
                TransferReceipt(
                    receipt_id=f"R{index}",
                    part_id=part_id,
                    origin=home,
                    destination=destination,
                    departed_at=departed,
                    effective_at=effective,
                )
            )

    borrow_links = []
    for lender, borrower in itertools.combinations([s.site_id for s in SITES], 2):
        if rng.random() < 0.5:
            borrow_links.append(BorrowLink(lender, borrower))

    qualifications = [
        Qualification(s.site_id, "default", inspection_hours=rng.choice([0, 1]))
        for s in SITES
        if rng.random() < 0.8
    ]

    areas = [
        ServiceArea(
            area_id=f"A{s.site_id}",
            site_id=s.site_id,
            required_parts=rng.randint(0, 2),
            support_radius=rng.choice([1.0, 2.5, 5.0]),
            preparation_lead=rng.choice([0, 0, 1]),
        )
        for s in SITES
        if rng.random() < 0.7
    ]
    if not areas:
        areas = [ServiceArea("A0", "N", required_parts=1, support_radius=5.0)]

    windows = []
    for index in range(rng.randint(1, 2)):
        picks = rng.sample(
            areas, k=rng.randint(1, min(2, len(areas)))
        )
        start = rng.choice([0, 3, 6, 12])
        windows.append(
            ServiceWindow(
                window_id=f"W{index}",
                start=start,
                end=start + rng.choice([10, 20, 30]),
                area_ids=tuple(a.area_id for a in picks),
            )
        )

    return Scenario(
        sites=SITES,
        parts=tuple(parts),
        receipts=tuple(receipts),
        borrow_links=tuple(borrow_links),
        areas=tuple(areas),
        windows=tuple(windows),
        qualifications=tuple(qualifications),
        transport_speed=rng.choice([1.0, 2.0]),
    )


def brute_force_covered(scenario: Scenario, window: ServiceWindow) -> int:
    """Largest number of positions fillable by an injective part assignment."""
    area_map = scenario.area_map()
    site_map = scenario.site_map()
    qualifications = scenario.qualification_map()
    positions = [
        (area_id, index)
        for area_id in window.area_ids
        for index in range(area_map[area_id].required_parts)
    ]
    if not positions:
        return 0

    admissible: dict[tuple[str, int], set[str]] = {}
    for position in positions:
        area = area_map[position[0]]
        allowed: set[str] = set()
        for part in scenario.parts:
            entry = _evaluate_part_for_area(
                scenario,
                part,
                area,
                window,
                site_map,
                qualifications,
                scenario.receipts_for(part.part_id),
            )
            if any(
                route.ready_at <= window.start and route.hold_until >= window.end
                for route in entry.routes
            ):
                allowed.add(part.part_id)
        admissible[position] = allowed

    part_ids = [p.part_id for p in scenario.parts]
    best = 0
    for count in range(min(len(positions), len(part_ids)), 0, -1):
        for chosen_positions in itertools.combinations(positions, count):
            pool = set(part_ids)
            for position in chosen_positions:
                pool &= admissible[position]
            if len(pool) >= count:
                best = count
                break
        if best:
            break
    return best


class BruteForceCrossCheck(unittest.TestCase):
    def test_engine_matches_brute_force(self) -> None:
        rng = random.Random(20261130)
        for trial in range(60):
            scenario = random_scenario(rng)
            report = verify(scenario)
            for window, report_window in zip(scenario.windows, report.windows):
                expected = brute_force_covered(scenario, window)
                self.assertEqual(
                    report_window.total_covered,
                    expected,
                    f"trial {trial} window {window.window_id}",
                )
                self.assertEqual(
                    report_window.total_required,
                    sum(
                        scenario.area_map()[a].required_parts for a in window.area_ids
                    ),
                )


class InvariantTests(unittest.TestCase):
    def test_assignments_are_injective_and_plausible(self) -> None:
        rng = random.Random(7)
        for _ in range(40):
            scenario = random_scenario(rng)
            report = verify(scenario)
            site_map = scenario.site_map()
            for window, window_report in zip(scenario.windows, report.windows):
                used: list[str] = []
                for area_report in window_report.areas:
                    area = scenario.area_map()[area_report.area_id]
                    self.assertEqual(area_report.covered, len(area_report.assigned))
                    self.assertEqual(
                        area_report.shortfall,
                        area.required_parts - area_report.covered,
                    )
                    self.assertEqual(
                        len(area_report.missing_positions), area_report.shortfall
                    )
                    for assigned in area_report.assigned:
                        used.append(assigned.part_id)
                        self.assertLessEqual(assigned.ready_at, window.start)
                        part = scenario.part_map()[assigned.part_id]
                        self.assertGreaterEqual(part.expires_at(), window.end)
                        if assigned.via_borrow:
                            supplier = site_map[assigned.supplier]
                            target = site_map[area.site_id]
                            self.assertLessEqual(
                                distance_between(supplier, target),
                                area.support_radius,
                            )
                self.assertEqual(len(used), len(set(used)))

    def test_joint_never_exceeds_sum_of_independent(self) -> None:
        rng = random.Random(11)
        for _ in range(40):
            scenario = random_scenario(rng)
            report = verify(scenario)
            for window, window_report in zip(scenario.windows, report.windows):
                upper = sum(
                    independent_coverage(scenario, window, area_id)
                    for area_id in window.area_ids
                )
                self.assertLessEqual(window_report.total_covered, upper)

    def test_covered_window_uses_every_position(self) -> None:
        rng = random.Random(13)
        for _ in range(40):
            scenario = random_scenario(rng)
            report = verify(scenario)
            for window, window_report in zip(scenario.windows, report.windows):
                if window_report.covered:
                    self.assertEqual(
                        window_report.total_covered, window_report.total_required
                    )
                    self.assertEqual(
                        window_report.earliest_recoverable_at, window.start
                    )

    def test_assigned_suppliers_are_real_stationed_spans(self) -> None:
        rng = random.Random(17)
        for _ in range(40):
            scenario = random_scenario(rng)
            report = verify(scenario)
            for window, window_report in zip(scenario.windows, report.windows):
                for area_report in window_report.areas:
                    for assigned in area_report.assigned:
                        part = scenario.part_map()[assigned.part_id]
                        spans = availability_intervals(
                            part, scenario.receipts_for(part.part_id)
                        )
                        self.assertTrue(
                            any(span.site_id == assigned.supplier for span in spans),
                            (assigned, spans),
                        )
                        # A local assignment means the area site is the supplier.
                        if not assigned.via_borrow:
                            self.assertEqual(
                                assigned.supplier,
                                scenario.area_map()[area_report.area_id].site_id,
                            )
                        # The part must stay certified across the whole window.
                        self.assertGreaterEqual(part.expires_at(), window.end)

    def test_ledger_and_availability_never_overlap_in_transit(self) -> None:
        rng = random.Random(19)
        for _ in range(40):
            scenario = random_scenario(rng)
            moments = {0, 3, 6, 12, 20}
            for moment in moments:
                on_hand = parts_on_hand_at(scenario, moment)
                claims = ledger_claims_at(scenario, moment)
                for site_id, part_ids in on_hand.items():
                    self.assertEqual(part_ids, sorted(part_ids))
                    self.assertTrue(set(part_ids) <= {
                        entry["part_id"] for entry in claims[site_id]
                    })
                # A part may appear in two ledgers only when one says "sent"
                # and the other "received"; never in both as "owned".
                owned: dict[str, list[str]] = {}
                for site_id, entries in claims.items():
                    for entry in entries:
                        if entry["state"] == "owned":
                            owned.setdefault(entry["part_id"], []).append(site_id)
                for part_id, sites in owned.items():
                    self.assertEqual(len(sites), 1, (part_id, sites))


class TimingHelperTests(unittest.TestCase):
    def test_travel_hours_rounds_up(self) -> None:
        self.assertEqual(travel_hours(0.0, 1.0), 0)
        self.assertEqual(travel_hours(0.1, 1.0), 1)
        self.assertEqual(travel_hours(4.0, 2.0), 2)
        self.assertEqual(travel_hours(4.1, 2.0), 3)

    def test_distance_is_euclidean(self) -> None:
        self.assertAlmostEqual(distance_between(SITES[0], SITES[1]), 2.0)
        self.assertAlmostEqual(distance_between(SITES[0], SITES[3]), 4.0)


if __name__ == "__main__":
    unittest.main()
