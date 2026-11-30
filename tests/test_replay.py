"""Tests for the cooling-maintenance replay verifier.

Run from the repository root with::

    python3 -m unittest discover -s tests -v

Every expected number below is hand-derived from the replay policy documented
in ``cooling_maintenance.engine``; the tests assert the concrete allocations,
margins, and first-failure points, not merely truthiness.
"""

from __future__ import annotations

import unittest

from cooling_maintenance import (
    Cabinet,
    CoolingUnit,
    Failure,
    MaintenanceOrder,
    ReplayInputError,
    Switch,
    default_ramp_percent,
    replay,
)


def make_order(units, regions, cabinets, switches=(), spin_up=2):
    return MaintenanceOrder(
        units=units,
        regions=regions,
        cabinets=cabinets,
        switches=list(switches),
        spin_up=spin_up,
    )


class SingleGroupReplayTests(unittest.TestCase):
    def test_exact_trace_with_switch_and_ramp(self):
        # Unit A (6) is switched off at cell 1 and ramps 30 %, 60 % because
        # spin_up=3.  Unit B (4) carries the cabinet meanwhile.  The margin
        # capacity defaults to the initial margin of 2, so spare cooling may
        # only refill the margin up to 2.
        #
        # cell 0: heat 4, margin 2 -> need 2, A covers it; 2 units of A are
        #         spare and refill the margin to 2.  Delivery 4, margin 2.
        # cell 1: A off; B (4) covers the 6-unit heat down to margin 0.
        # cell 2: A = floor(6*30%) = 1, B 4 -> 5 covers heat 5, margin stays 0.
        # cell 3: A = floor(6*60%) = 3, B 4 -> heat 4 needs 4, B tops it up;
        #         the remaining 2 units of B refill the margin to 2.
        order = make_order(
            units=[
                CoolingUnit("A", {"r1": 6}, ramp_percent=(30, 60)),
                CoolingUnit("B", {"r1": 4}),
            ],
            regions={"r1": ["A", "B"]},
            cabinets=[Cabinet("c1", "r1", [4, 6, 5, 4], initial_margin=2)],
            switches=[Switch("A", 1)],
            spin_up=3,
        )
        result = replay(order)

        self.assertTrue(result.feasible)
        self.assertIsNone(result.failure)
        self.assertEqual(
            [cell.percent["A"] for cell in result.cells], [100, 0, 30, 60]
        )
        self.assertEqual(
            [cell.percent["B"] for cell in result.cells], [100, 100, 100, 100]
        )
        self.assertEqual(
            [cell.cabinet["c1"] for cell in result.cells], [4, 4, 5, 6]
        )
        self.assertEqual(
            [cell.margin_after["c1"] for cell in result.cells], [2, 0, 0, 2]
        )
        self.assertEqual(result.min_margin, 0)
        self.assertEqual(result.min_margin_at, ("c1", 1))
        self.assertEqual(
            result.cells[2].unit_to_region, {("A", "r1"): 1, ("B", "r1"): 4}
        )

    def test_ramp_percent_is_floored_per_region(self):
        # A has a 7-unit ceiling: 7 * 33 // 100 = 2 and 7 * 66 // 100 = 4.
        # Unit D (4) covers cell 0 while A is off, so the order stays feasible.
        order = make_order(
            units=[
                CoolingUnit("A", {"r1": 7}, ramp_percent=(33, 66)),
                CoolingUnit("D", {"r1": 4}),
            ],
            regions={"r1": ["A", "D"]},
            cabinets=[Cabinet("c1", "r1", [2, 4, 4, 4], initial_margin=0)],
            switches=[Switch("A", 0)],
            spin_up=3,
        )
        result = replay(order)

        self.assertTrue(result.feasible)
        by_cell = {cell.cell: cell for cell in result.cells}
        self.assertEqual([by_cell[i].percent["A"] for i in range(4)],
                         [0, 33, 66, 100])
        self.assertEqual(by_cell[0].unit_to_region, {("D", "r1"): 2})
        self.assertEqual(by_cell[1].unit_to_region, {("A", "r1"): 2, ("D", "r1"): 2})
        self.assertEqual(by_cell[2].unit_to_region, {("A", "r1"): 4})
        self.assertEqual(by_cell[3].unit_to_region, {("A", "r1"): 4})

    def test_unused_cooling_is_not_carried_to_the_next_cell(self):
        # Cell 0 needs nothing beyond its margin and can only use 1 unit of A
        # (margin capacity = initial margin = 1).  The other 4 units of cell-0
        # cooling are lost.  Cell 1 needs 6 but only 5 exist in that cell, so
        # the order fails there.
        order = make_order(
            units=[CoolingUnit("A", {"r1": 5})],
            regions={"r1": ["A"]},
            cabinets=[Cabinet("c1", "r1", [1, 7, 1], initial_margin=1)],
        )
        result = replay(order)

        self.assertFalse(result.feasible)
        self.assertEqual(result.failure.cell, 1)
        self.assertEqual(result.failure.region, "r1")
        self.assertEqual(result.failure.cabinet, "c1")
        self.assertEqual(len(result.cells), 1)
        self.assertEqual(result.cells[0].cabinet["c1"], 1)
        self.assertEqual(result.cells[0].margin_after["c1"], 1)

    def test_heat_recedes_only_through_allocated_cooling(self):
        # Cell 1 has 4 spare units and recharges the margin to its capacity of
        # 2.  Cell 2 then needs 4 and gets exactly 4.  Without the allocation
        # actually made in cell 1 the margin would stay at 0 and cell 2 would
        # fail.
        order = make_order(
            units=[CoolingUnit("A", {"r1": 6})],
            regions={"r1": ["A"]},
            cabinets=[
                Cabinet("c1", "r1", [6, 2, 6], initial_margin=0, margin_capacity=2)
            ],
        )
        result = replay(order)

        self.assertTrue(result.feasible)
        self.assertEqual([cell.cabinet["c1"] for cell in result.cells], [6, 4, 6])
        self.assertEqual(
            [cell.margin_after["c1"] for cell in result.cells], [0, 2, 2]
        )
        self.assertEqual(result.min_margin, 0)

    def test_margin_cannot_recover_while_unit_is_off(self):
        # A is off in cell 1, so nothing can recharge the margin; cell 1 needs
        # 2 units of margin but has 0 left and no cooling at all.
        order = make_order(
            units=[CoolingUnit("A", {"r1": 6})],
            regions={"r1": ["A"]},
            cabinets=[
                Cabinet("c1", "r1", [6, 2, 6], initial_margin=0, margin_capacity=2)
            ],
            switches=[Switch("A", 1)],
            spin_up=2,
        )
        result = replay(order)

        self.assertFalse(result.feasible)
        self.assertEqual(result.failure.cell, 1)
        self.assertEqual(result.failure.region, "r1")
        self.assertEqual([cell.cell for cell in result.cells], [0])
        self.assertIn("short by 2", result.failure.reason)

    def test_failure_at_cell_zero_with_insufficient_initial_margin(self):
        order = make_order(
            units=[CoolingUnit("A", {"r1": 3})],
            regions={"r1": ["A"]},
            cabinets=[Cabinet("c1", "r1", [5, 1], initial_margin=1)],
        )
        result = replay(order)

        self.assertFalse(result.feasible)
        self.assertEqual(result.failure.cell, 0)
        self.assertEqual(result.failure.region, "r1")
        self.assertEqual(result.cells, ())
        self.assertIn("short by 1", result.failure.reason)

    def test_failure_reports_first_bad_cell_only(self):
        order = make_order(
            units=[CoolingUnit("A", {"r1": 4})],
            regions={"r1": ["A"]},
            cabinets=[Cabinet("c1", "r1", [4, 4, 6, 6], initial_margin=0)],
        )
        result = replay(order)

        self.assertFalse(result.feasible)
        self.assertEqual(result.failure.cell, 2)
        self.assertEqual([c.cell for c in result.cells], [0, 1])


class TwoGroupTests(unittest.TestCase):
    def test_two_groups_verify_independently(self):
        order_r1 = make_order(
            units=[CoolingUnit("A", {"r1": 8})],
            regions={"r1": ["A"]},
            cabinets=[Cabinet("x", "r1", [8, 4, 8, 4], initial_margin=4)],
        )
        order_r2 = make_order(
            units=[CoolingUnit("C", {"r2": 6})],
            regions={"r2": ["C"]},
            cabinets=[Cabinet("y", "r2", [6, 3, 6, 3], initial_margin=3)],
        )
        first = replay(order_r1)
        second = replay(order_r2)

        self.assertTrue(first.feasible)
        self.assertTrue(second.feasible)
        # Each cabinet is exactly balanced, so its margin never moves.
        self.assertEqual(first.min_margin, 4)
        self.assertEqual(first.min_margin_at, ("x", 0))
        self.assertEqual(second.min_margin, 3)
        self.assertEqual(second.min_margin_at, ("y", 0))

    def test_two_groups_pass_in_one_order(self):
        order = make_order(
            units=[
                CoolingUnit("A", {"r1": 8}),
                CoolingUnit("C", {"r2": 6}),
            ],
            regions={"r1": ["A"], "r2": ["C"]},
            cabinets=[
                Cabinet("x", "r1", [8, 4, 8, 4], initial_margin=4),
                Cabinet("y", "r2", [6, 3, 6, 3], initial_margin=3),
            ],
        )
        result = replay(order)

        self.assertTrue(result.feasible)
        self.assertEqual(len(result.cells), 4)
        self.assertEqual([c.margin_after["x"] for c in result.cells], [4, 4, 4, 4])
        self.assertEqual([c.margin_after["y"] for c in result.cells], [3, 3, 3, 3])
        self.assertEqual(result.min_margin, 3)
        self.assertEqual(result.min_margin_at, ("y", 0))


    def test_one_group_passes_while_the_other_fails(self):
        # Group r1 is balanced and replays to the end.  Group r2 runs out of
        # margin at cell 2, and the failure is attributed to r2 / cabinet y,
        # with the r1 cells still reported.
        order = make_order(
            units=[CoolingUnit("A", {"r1": 4}), CoolingUnit("C", {"r2": 4})],
            regions={"r1": ["A"], "r2": ["C"]},
            cabinets=[
                Cabinet("x", "r1", [4, 4, 4], initial_margin=0),
                Cabinet("y", "r2", [4, 4, 6], initial_margin=0),
            ],
        )
        result = replay(order)

        self.assertFalse(result.feasible)
        self.assertEqual(result.failure.cell, 2)
        self.assertEqual(result.failure.region, "r2")
        self.assertEqual(result.failure.cabinet, "y")
        self.assertEqual([cell.cell for cell in result.cells], [0, 1])
        self.assertEqual(result.min_margin, 0)
        self.assertEqual(result.min_margin_at, ("x", 0))


class SharedStandbyTests(unittest.TestCase):
    def test_shared_standby_ceiling_insufficient_at_same_cell(self):
        # Two mains are switched off together.  The standby can serve both
        # regions but its per-cell total ceiling is 4, while the two regions
        # need 4 + 4 = 8 in the same cell.  The standby must not be counted
        # twice: r1 is granted first (declaration order) and consumes the whole
        # ceiling, so r2 is the region that starves and the first failure is
        # cell 0 / r2 with a shortfall of 4.
        order = make_order(
            units=[
                CoolingUnit("M1", {"r1": 4}),
                CoolingUnit("M2", {"r2": 4}),
                CoolingUnit("S", {"r1": 4, "r2": 4}, cell_limit=4),
            ],
            regions={"r1": ["M1", "S"], "r2": ["M2", "S"]},
            cabinets=[
                Cabinet("x", "r1", [4, 4, 4, 4], initial_margin=0),
                Cabinet("y", "r2", [4, 4, 4, 4], initial_margin=0),
            ],
            switches=[Switch("M1", 0), Switch("M2", 0)],
        )
        result = replay(order)

        self.assertFalse(result.feasible)
        self.assertEqual(result.failure.cell, 0)
        self.assertEqual(result.failure.region, "r2")
        self.assertEqual(result.failure.cabinet, "y")
        self.assertIn("short by 4", result.failure.reason)
        self.assertIn("is routed 0 at this cell", result.failure.reason)
        self.assertEqual(result.cells, ())

    def test_shared_standby_with_enough_ceiling_passes_and_splits(self):
        # Same outage, but the standby now has an 8-unit total ceiling, so it
        # can cover both regions in the same cell.
        order = make_order(
            units=[
                CoolingUnit("M1", {"r1": 4}),
                CoolingUnit("M2", {"r2": 4}),
                CoolingUnit("S", {"r1": 4, "r2": 4}, cell_limit=8),
            ],
            regions={"r1": ["M1", "S"], "r2": ["M2", "S"]},
            cabinets=[
                Cabinet("x", "r1", [4, 4, 4, 4], initial_margin=0),
                Cabinet("y", "r2", [4, 4, 4, 4], initial_margin=0),
            ],
            switches=[Switch("M1", 0), Switch("M2", 0)],
        )
        result = replay(order)

        self.assertTrue(result.feasible)
        cell0 = result.cells[0]
        self.assertEqual(cell0.percent, {"M1": 0, "M2": 0, "S": 100})
        self.assertEqual(cell0.unit_to_region, {("S", "r1"): 4, ("S", "r2"): 4})
        self.assertEqual(cell0.cabinet, {"x": 4, "y": 4})
        self.assertEqual(cell0.margin_after, {"x": 0, "y": 0})
        # Cell 2: the mains are back and the standby's split is released.
        self.assertEqual(result.cells[2].unit_to_region, {("M1", "r1"): 4, ("M2", "r2"): 4})
        self.assertEqual(result.min_margin, 0)

    def test_shared_standby_sufficient_only_when_split_across_regions(self):
        # Region r1 alone cannot absorb the standby (it only needs 1), but the
        # combined demand of both regions exactly fits the 4-unit ceiling.
        order = make_order(
            units=[
                CoolingUnit("M1", {"r1": 1}),
                CoolingUnit("M2", {"r2": 3}),
                CoolingUnit("S", {"r1": 4, "r2": 4}, cell_limit=4),
            ],
            regions={"r1": ["M1", "S"], "r2": ["M2", "S"]},
            cabinets=[
                Cabinet("x", "r1", [1, 1], initial_margin=0),
                Cabinet("y", "r2", [3, 3], initial_margin=0),
            ],
            switches=[Switch("M1", 0), Switch("M2", 0)],
        )
        result = replay(order)

        self.assertTrue(result.feasible)
        self.assertEqual(result.cells[0].unit_to_region, {("S", "r1"): 1, ("S", "r2"): 3})
        self.assertEqual(result.cells[0].cabinet, {"x": 1, "y": 3})

    def test_routing_is_capacity_exact_not_greedy(self):
        # r1 lists S first, but taking S for r1 would starve r2, which has no
        # other unit.  The routing must give r1's 4 units to M1 and leave S for
        # r2, even though a greedy first-fit over declaration order would fail.
        order = make_order(
            units=[
                CoolingUnit("M1", {"r1": 4}),
                CoolingUnit("S", {"r1": 4, "r2": 4}, cell_limit=4),
            ],
            regions={"r1": ["S", "M1"], "r2": ["S"]},
            cabinets=[
                Cabinet("x", "r1", [4, 4], initial_margin=0),
                Cabinet("y", "r2", [4, 4], initial_margin=0),
            ],
        )
        result = replay(order)

        self.assertTrue(result.feasible)
        self.assertEqual(
            result.cells[0].unit_to_region, {("M1", "r1"): 4, ("S", "r2"): 4}
        )
        self.assertEqual(result.cells[0].cabinet, {"x": 4, "y": 4})

    def test_shared_standby_split_survives_one_main_ramping(self):
        # M1 switches at cell 0 and ramps 50 %, 100 % (spin_up=3).  M2 switches
        # at cell 1.  At cell 1 M1 delivers floor(4*50/100) = 2 to r1 and M2 is
        # off, so the standby must split 6 units: 2 to r1 and 4 to r2.
        order = make_order(
            units=[
                CoolingUnit("M1", {"r1": 4}, ramp_percent=(50, 100)),
                CoolingUnit("M2", {"r2": 4}),
                CoolingUnit("S", {"r1": 4, "r2": 4}, cell_limit=6),
            ],
            regions={"r1": ["M1", "S"], "r2": ["M2", "S"]},
            cabinets=[
                Cabinet("x", "r1", [4, 4, 4], initial_margin=0),
                Cabinet("y", "r2", [4, 4, 4], initial_margin=0),
            ],
            switches=[Switch("M1", 0), Switch("M2", 1)],
            spin_up=3,
        )
        result = replay(order)

        self.assertTrue(result.feasible)
        self.assertEqual(result.cells[1].percent["M1"], 50)
        self.assertEqual(
            result.cells[1].unit_to_region,
            {("M1", "r1"): 2, ("S", "r1"): 2, ("S", "r2"): 4},
        )
        self.assertEqual(result.cells[1].cabinet, {"x": 4, "y": 4})
        self.assertEqual(
            [c.margin_after for c in result.cells],
            [{"x": 0, "y": 0}] * 3,
        )

    def test_ramping_main_without_standby_capacity_fails_at_that_cell(self):
        # Same outage, but the standby's total ceiling is only 4, so at cell 1
        # (M1 at 2 units, M2 off) r2 needs 4 and can only get 2.
        order = make_order(
            units=[
                CoolingUnit("M1", {"r1": 4}, ramp_percent=(50, 100)),
                CoolingUnit("M2", {"r2": 4}),
                CoolingUnit("S", {"r1": 4, "r2": 4}, cell_limit=4),
            ],
            regions={"r1": ["M1", "S"], "r2": ["M2", "S"]},
            cabinets=[
                Cabinet("x", "r1", [4, 4, 4], initial_margin=0),
                Cabinet("y", "r2", [4, 4, 4], initial_margin=0),
            ],
            switches=[Switch("M1", 0), Switch("M2", 1)],
            spin_up=3,
        )
        result = replay(order)

        self.assertFalse(result.feasible)
        self.assertEqual(result.failure.cell, 1)
        self.assertEqual(result.failure.region, "r2")
        self.assertEqual([c.cell for c in result.cells], [0])
        self.assertIn("short by 2", result.failure.reason)


class ValidationTests(unittest.TestCase):
    def test_default_ramp_is_linear_and_ends_below_full(self):
        self.assertEqual(default_ramp_percent(2), (50,))
        self.assertEqual(default_ramp_percent(3), (33, 66))
        self.assertEqual(default_ramp_percent(5), (20, 40, 60, 80))

    def test_ramp_length_mismatch_rejected(self):
        with self.assertRaises(ReplayInputError):
            make_order(
                units=[CoolingUnit("A", {"r1": 4}, ramp_percent=(50, 80))],
                regions={"r1": ["A"]},
                cabinets=[Cabinet("c1", "r1", [1], initial_margin=1)],
                spin_up=2,
            )

    def test_spin_up_one_means_off_for_exactly_one_cell(self):
        # spin_up=1 has no ramp entries: the unit is back at full capacity in
        # the very next cell.  Cell 1 has no cooling and only 1 unit of margin,
        # so it needs 1 more than the margin can cover and fails there.
        order = make_order(
            units=[CoolingUnit("A", {"r1": 4})],
            regions={"r1": ["A"]},
            cabinets=[Cabinet("c1", "r1", [2, 2, 2], initial_margin=1)],
            switches=[Switch("A", 1)],
            spin_up=1,
        )
        self.assertEqual(default_ramp_percent(1), ())
        result = replay(order)

        self.assertFalse(result.feasible)
        self.assertEqual(result.failure.cell, 1)
        self.assertEqual([c.percent["A"] for c in result.cells], [100])
        self.assertEqual(result.cells[0].margin_after["c1"], 1)

    def test_order_without_cabinets_is_trivially_feasible(self):
        order = MaintenanceOrder(
            units=[CoolingUnit("A", {"r1": 4})],
            regions={"r1": ["A"]},
            cabinets=[],
        )
        result = replay(order)
        self.assertTrue(result.feasible)
        self.assertEqual(result.cells, ())
        self.assertIsNone(result.min_margin)
        self.assertIsNone(result.min_margin_at)

    def test_switch_outside_replay_window_rejected(self):
        with self.assertRaises(ReplayInputError):
            make_order(
                units=[CoolingUnit("A", {"r1": 4})],
                regions={"r1": ["A"]},
                cabinets=[Cabinet("c1", "r1", [1, 1], initial_margin=1)],
                switches=[Switch("A", 2)],
            )

    def test_overlapping_switch_windows_take_the_minimum_percentage(self):
        # Cell 1 is inside two windows: the first switch is one cell in (50 %)
        # and the second fires at cell 1 (off, 0 %), so A is off at cell 1.
        order = make_order(
            units=[CoolingUnit("A", {"r1": 4}, ramp_percent=(50, 100))],
            regions={"r1": ["A"]},
            cabinets=[Cabinet("c1", "r1", [0, 0, 0, 0], initial_margin=1)],
            switches=[Switch("A", 0), Switch("A", 1)],
            spin_up=3,
        )
        result = replay(order)
        self.assertTrue(result.feasible)
        self.assertEqual([cell.percent["A"] for cell in result.cells],
                         [0, 0, 50, 100])

    def test_duplicate_switch_rejected(self):
        with self.assertRaises(ReplayInputError):
            make_order(
                units=[CoolingUnit("A", {"r1": 4})],
                regions={"r1": ["A"]},
                cabinets=[Cabinet("c1", "r1", [1, 1], initial_margin=1)],
                switches=[Switch("A", 0), Switch("A", 0)],
            )

    def test_cabinet_profile_lengths_must_agree(self):
        with self.assertRaises(ReplayInputError):
            make_order(
                units=[CoolingUnit("A", {"r1": 4})],
                regions={"r1": ["A"]},
                cabinets=[
                    Cabinet("c1", "r1", [1, 1], initial_margin=1),
                    Cabinet("c2", "r1", [1], initial_margin=1),
                ],
            )

    def test_region_membership_must_be_consistent(self):
        with self.assertRaises(ReplayInputError):
            make_order(
                units=[CoolingUnit("A", {"r1": 4})],
                regions={"r1": ["A"], "r2": ["A"]},
                cabinets=[Cabinet("c1", "r1", [1], initial_margin=1)],
            )

    def test_negative_heat_rejected(self):
        with self.assertRaises(ReplayInputError):
            Cabinet("c1", "r1", [1, -1], initial_margin=1)

    def test_initial_margin_above_capacity_rejected(self):
        with self.assertRaises(ReplayInputError):
            Cabinet("c1", "r1", [1], initial_margin=3, margin_capacity=2)

    def test_negative_capacity_rejected(self):
        with self.assertRaises(ReplayInputError):
            CoolingUnit("A", {"r1": -1})

    def test_switch_cell_must_be_non_negative(self):
        with self.assertRaises(ReplayInputError):
            Switch("A", -1)


if __name__ == "__main__":
    unittest.main()
