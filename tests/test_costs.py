"""Cost arithmetic: layer-switch origins, seek charging, accumulation.

Convention under test: ``layer_direction[L]`` governs how the head behaves
when it *enters* layer ``L``. ``same_direction`` keeps radial phase (seek
starts from the optically aligned track); ``opposite_direction`` re-enters at
that layer's band edge.
"""

import itertools
import unittest

from block_planner import (
    CostModel,
    DriveGeometry,
    OPPOSITE_DIRECTION,
    SAME_DIRECTION,
    PlanError,
)


def model(direction, **kw):
    base = dict(
        tabs_per_track=1,
        tracks_per_layer=8,
        layer_direction=direction,
        track_seek_cost=1,
        layer_switch_cost=4,
    )
    base.update(kw)
    return CostModel(DriveGeometry(**base))


class SameDirectionEntryTests(unittest.TestCase):
    def setUp(self):
        self.model = model((SAME_DIRECTION, SAME_DIRECTION))

    def test_aligned_seek_origin(self):
        cost = self.model.move(2, 10)  # L0 track 2 -> L1 track 2
        self.assertTrue(cost.layer_changed)
        self.assertEqual(cost.seek_origin, 10)
        self.assertEqual(cost.distance, 0)
        self.assertEqual(cost.switch_cost, 4)
        self.assertEqual(cost.seek_cost, 0)
        self.assertEqual(cost.total, 4)

    def test_aligned_origin_with_radial_offset(self):
        cost = self.model.move(2, 13)  # L1 track 5
        self.assertEqual(cost.seek_origin, 10)
        self.assertEqual(cost.distance, 3)
        self.assertEqual(cost.seek_cost, 3)
        self.assertEqual(cost.total, 7)

    def test_return_to_layer_zero_keeps_phase(self):
        cost = self.model.move(13, 2)  # L1 track 5 -> L0 track 2
        self.assertEqual(cost.seek_origin, 5)
        self.assertEqual(cost.distance, 3)
        self.assertEqual(cost.total, 7)

    def test_same_layer_has_no_switch_and_full_distance(self):
        cost = self.model.move(1, 6)
        self.assertFalse(cost.layer_changed)
        self.assertEqual(cost.switch_cost, 0)
        self.assertEqual(cost.distance, 5)
        self.assertEqual(cost.total, 5)


class OppositeDirectionEntryTests(unittest.TestCase):
    def setUp(self):
        self.model = model((SAME_DIRECTION, OPPOSITE_DIRECTION))

    def test_seek_starts_at_band_edge(self):
        cost = self.model.move(2, 10)
        self.assertTrue(cost.layer_changed)
        self.assertEqual(cost.seek_origin, 8)
        self.assertEqual(cost.distance, 2)
        self.assertEqual(cost.switch_cost, 4)
        self.assertEqual(cost.total, 6)

    def test_origin_is_independent_of_source_track(self):
        a = self.model.move(1, 14)
        b = self.model.move(7, 14)
        self.assertEqual(a.seek_origin, 8)
        self.assertEqual(b.seek_origin, 8)
        self.assertEqual(a.total, 10)
        self.assertEqual(b.total, 10)

    def test_entry_into_layer_zero_can_also_be_opposite(self):
        m = model((OPPOSITE_DIRECTION, SAME_DIRECTION))
        cost = m.move(11, 6)  # entering layer 0 (opposite) -> edge 0
        self.assertEqual(cost.seek_origin, 0)
        self.assertEqual(cost.distance, 6)
        self.assertEqual(cost.total, 10)

    def test_pair_asymmetry_changes_total(self):
        aligned = model((SAME_DIRECTION, SAME_DIRECTION)).move(3, 14)
        reversed_ = model((SAME_DIRECTION, OPPOSITE_DIRECTION)).move(3, 14)
        self.assertEqual(aligned.seek_origin, 11)
        self.assertEqual(reversed_.seek_origin, 8)
        self.assertEqual(aligned.total, 4 + 3)
        self.assertEqual(reversed_.total, 4 + 6)


class ChargingTests(unittest.TestCase):
    def setUp(self):
        self.model = model(
            (SAME_DIRECTION, OPPOSITE_DIRECTION), tabs_per_track=2, track_seek_cost=3, layer_switch_cost=7
        )

    def test_seek_and_switch_are_separate_components(self):
        cost = self.model.move(5, 9)  # L1, opposite entry, edge 8
        self.assertEqual(cost.seek_origin, 8)
        self.assertEqual(cost.distance, 1)
        self.assertEqual(cost.seek_cost, 3)
        self.assertEqual(cost.switch_cost, 7)
        self.assertEqual(cost.total, 10)
        self.assertEqual(cost.total, cost.seek_cost + cost.switch_cost)

    def test_unknown_head_is_free(self):
        cost = self.model.move(None, 11)
        self.assertEqual(cost.total, 0)
        self.assertEqual(cost.distance, 0)
        self.assertFalse(cost.layer_changed)

    def test_validation(self):
        with self.assertRaises(PlanError):
            self.model.move(0, 16)
        with self.assertRaises(PlanError):
            self.model.move(-1, 0)
        with self.assertRaises(PlanError):
            self.model.move(True, 0)


class RouteAccumulationTests(unittest.TestCase):
    def test_four_leg_route_hand_computed(self):
        # directions: entering L1 is reversed (edge 8), entering L0 keeps phase.
        m = model(
            (SAME_DIRECTION, OPPOSITE_DIRECTION), track_seek_cost=2, layer_switch_cost=5
        )
        legs = [
            m.move(1, 5),   # same layer: |5-1|*2 = 8
            m.move(5, 9),   # L0->L1 opposite: edge 8, |9-8|*2 + 5 = 7
            m.move(9, 14),  # same layer: |14-9|*2 = 10
            m.move(14, 3),  # L1->L0 same-direction: aligned 3-8 = -5? see below
        ]
        # entering L0 from L1 track 14 (layer-1 track 6) aligns to track 6,
        # so |3-6|*2 + 5 = 11.
        self.assertEqual([leg.total for leg in legs], [8, 7, 10, 11])
        self.assertEqual(sum(leg.total for leg in legs), 36)

    def test_zero_distance_layer_change_costs_only_switch(self):
        m = model((SAME_DIRECTION, SAME_DIRECTION), layer_switch_cost=9)
        for frm in range(8):
            cost = m.move(frm, frm + 8)
            self.assertEqual(cost.seek_cost, 0)
            self.assertEqual(cost.switch_cost, 9)
            self.assertEqual(cost.total, 9)

    def test_every_pair_matches_the_stated_rule(self):
        m = model((SAME_DIRECTION, OPPOSITE_DIRECTION))
        for frm, to in itertools.product(range(16), repeat=2):
            cost = m.move(frm, to)
            f_layer, t_layer = frm // 8, to // 8
            if f_layer == t_layer:
                self.assertFalse(cost.layer_changed)
                self.assertEqual(cost.seek_origin, frm)
                self.assertEqual(cost.distance, abs(frm - to))
            elif t_layer == 1:
                self.assertEqual(cost.seek_origin, 8)
                self.assertEqual(cost.distance, abs(to - 8))
            else:
                self.assertEqual(cost.seek_origin, frm - 8)
                self.assertEqual(cost.distance, abs(to - (frm - 8)))
            self.assertEqual(cost.total, cost.seek_cost + cost.switch_cost)


if __name__ == "__main__":
    unittest.main()
