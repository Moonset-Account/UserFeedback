"""Bad-zone remap scenario with a step-by-step route cost recomputation.

Layout used throughout this module::

    DriveGeometry(tabs_per_track=4, tracks_per_layer=8,
                  spare_tracks_per_layer=2,
                  layer_direction=(SAME_DIRECTION, OPPOSITE_DIRECTION),
                  track_seek_cost=1, layer_switch_cost=4)
    DriveMap(zone_width=2, remaps={1: Remap(band=1, physical_start=18)})

Physical track numbering (stride = 8 logical + 2 spare = 10 per layer):

* layer 0: tracks 0..7 logical, 8..9 spare
* layer 1: tracks 10..17 logical, 18..19 spare

Canonical band 1 covers logical blocks 8..15 on layer 0, home tracks 2..3.
It is declared bad and remapped to the far end of layer 1's spare area
(tracks 18..19). So blocks 8..15 are *logically adjacent* to blocks 0..7 but
physically at the opposite end of the media, on the other layer. Blocks 16..23
(canonical band 2) stay on tracks 4..5 of layer 0.

Recomputation rule used by hand below:

* same-layer move: ``distance * seek_cost``;
* layer-changing move: ``distance * seek_cost + switch_cost`` where distance is
  measured from the entry origin -- the optically aligned track when entering
  a ``same_direction`` layer, the layer's band edge (first physical track of
  its run) when entering an ``opposite_direction`` layer.
"""

import unittest

from block_planner import (
    DriveGeometry,
    DriveMap,
    HeadState,
    OPPOSITE_DIRECTION,
    Remap,
    SAME_DIRECTION,
    make_request,
    plan_for_order,
    plan_reads,
    verify_schedule,
)

SEEK = 1
SWITCH = 4


def scenario():
    geometry = DriveGeometry(
        tabs_per_track=4,
        tracks_per_layer=8,
        spare_tracks_per_layer=2,
        layer_direction=(SAME_DIRECTION, OPPOSITE_DIRECTION),
        track_seek_cost=SEEK,
        layer_switch_cost=SWITCH,
    )
    remaps = {1: Remap(band=1, physical_start=18, note="bad zone relocated to far spare")}
    return DriveMap(geometry=geometry, zone_width=2, remaps=remaps)


def same_layer_cost(a, b):
    return abs(a - b) * SEEK


def into_opposite_layer_cost(from_track, to_track, band_edge):
    return abs(to_track - band_edge) * SEEK + SWITCH


def into_same_layer_cost(from_track, to_track, layer_stride, target_band_edge):
    aligned = target_band_edge + (from_track - layer_stride)
    return abs(to_track - aligned) * SEEK + SWITCH


class BadZoneLayoutTests(unittest.TestCase):
    def test_bad_band_is_logically_adjacent_but_physically_far(self):
        drive_map = scenario()
        self.assertEqual(drive_map.band_of_block(7), 0)
        self.assertEqual(drive_map.band_of_block(8), 1)
        # Canonical home would be tracks 2..3 of layer 0.
        self.assertEqual(drive_map.home_start(1), 2)
        # Actual placement: far spare tracks 18..19 of layer 1.
        self.assertEqual(drive_map.band_physical_start(1), 18)
        self.assertEqual(drive_map.resolve_block(8), (18, 0))
        self.assertEqual(drive_map.resolve_block(11), (18, 3))
        self.assertEqual(drive_map.resolve_block(12), (19, 0))
        self.assertEqual(drive_map.resolve_block(15), (19, 3))
        self.assertEqual(drive_map.layer_of_block(8), 1)
        # Neighbouring logical bands stay put on layer 0.
        self.assertEqual(drive_map.resolve_block(0), (0, 0))
        self.assertEqual(drive_map.resolve_block(16), (4, 0))

    def test_remap_keeps_band_extent_contiguous(self):
        drive_map = scenario()
        tracks = {drive_map.resolve_block(b)[0] for b in range(8, 16)}
        self.assertEqual(tracks, {18, 19})
        for b in range(8, 16):
            self.assertIn(drive_map.resolve_block(b)[1], (0, 1, 2, 3))

    def test_remap_does_not_shadow_live_data(self):
        # Constructor rejects a remap onto a live band's home extent.
        geometry = scenario().geometry
        with self.assertRaises(Exception):
            DriveMap(
                geometry=geometry,
                zone_width=2,
                remaps={1: Remap(band=1, physical_start=12)},
            )


class StepByStepRouteTests(unittest.TestCase):
    def setUp(self):
        self.drive_map = scenario()
        # a: first block of the bad band.
        # b: a normal block on track 0 plus the second block of the bad band.
        # c: both tracks of the bad band (shares block 8 with a).
        self.requests = [
            make_request("a", [8]),
            make_request("b", [0, 13]),
            make_request("c", [8, 12]),
        ]
        self.head = HeadState(physical_track=2)  # layer 0, track 2

    def test_track_set(self):
        plan = plan_reads(self.drive_map, self.head, self.requests)
        self.assertEqual(sorted(plan.schedule.tracks), [0, 18, 19])

    def test_plan_is_exact_optimal_and_matches_hand_enumeration(self):
        plan = plan_reads(self.drive_map, self.head, self.requests)

        # Hand enumeration of every visiting order, head at physical track 2.
        #   into L1 is OPPOSITE -> entry at layer-1 band edge 10
        #   into L0 is SAME     -> aligned track = from_track - 10
        routes = {
            (0, 18, 19): same_layer_cost(2, 0)
            + into_opposite_layer_cost(0, 18, 10)
            + same_layer_cost(18, 19),
            (0, 19, 18): same_layer_cost(2, 0)
            + into_opposite_layer_cost(0, 19, 10)
            + same_layer_cost(19, 18),
            (18, 19, 0): into_opposite_layer_cost(2, 18, 10)
            + same_layer_cost(18, 19)
            + into_same_layer_cost(19, 0, 10, 0),
            (18, 0, 19): into_opposite_layer_cost(2, 18, 10)
            + into_same_layer_cost(18, 0, 10, 0)
            + into_opposite_layer_cost(0, 19, 10),
            (19, 18, 0): into_opposite_layer_cost(2, 19, 10)
            + same_layer_cost(19, 18)
            + into_same_layer_cost(18, 0, 10, 0),
            (19, 0, 18): into_opposite_layer_cost(2, 19, 10)
            + into_same_layer_cost(19, 0, 10, 0)
            + into_opposite_layer_cost(0, 18, 10),
        }
        self.assertEqual(
            routes,
            {
                (0, 18, 19): 15,
                (0, 19, 18): 16,
                (18, 19, 0): 26,
                (18, 0, 19): 37,
                (19, 18, 0): 26,
                (19, 0, 18): 38,
            },
        )
        best = min(routes, key=routes.get)
        self.assertEqual(best, (0, 18, 19))
        self.assertEqual(plan.schedule.total_cost, 15)
        self.assertEqual(plan.schedule.tracks, (0, 18, 19))
        verify_schedule(plan, self.drive_map, self.requests)

    def test_leg_costs_recomputed_by_hand(self):
        plan = plan_reads(self.drive_map, self.head, self.requests)
        leg1, leg2, leg3 = plan.schedule.steps

        # Leg 1: layer 0 track 2 -> layer 0 track 0.
        self.assertFalse(leg1.move.layer_changed)
        self.assertEqual(leg1.move.distance, 2)
        self.assertEqual(leg1.move.seek_cost, 2)
        self.assertEqual(leg1.move.switch_cost, 0)
        self.assertEqual(leg1.cumulative_cost, 2)

        # Leg 2: layer 0 track 0 -> layer 1 track 18 (the relocated bad band).
        # Entering the opposite layer, the seek starts at the band edge 10.
        self.assertTrue(leg2.move.layer_changed)
        self.assertEqual(leg2.move.seek_origin, 10)
        self.assertEqual(leg2.move.distance, 8)
        self.assertEqual(leg2.move.seek_cost, 8)
        self.assertEqual(leg2.move.switch_cost, 4)
        self.assertEqual(leg2.cumulative_cost, 2 + 8 + 4)

        # Leg 3: layer 1 track 18 -> layer 1 track 19, same layer.
        self.assertFalse(leg3.move.layer_changed)
        self.assertEqual(leg3.move.distance, 1)
        self.assertEqual(leg3.move.seek_cost, 1)
        self.assertEqual(leg3.move.switch_cost, 0)
        self.assertEqual(leg3.cumulative_cost, 15)

        self.assertEqual([s.cost for s in plan.schedule.steps], [2, 12, 1])
        self.assertEqual(plan.schedule.total_cost, 15)

    def test_request_readiness_across_shared_blocks(self):
        plan = plan_reads(self.drive_map, self.head, self.requests)
        schedule = plan.schedule
        # a (block 8) completes on track 18 at tick 14. c needs block 8 there
        # plus block 12 on track 19, so it completes at tick 15 together with
        # b, whose block 13 also lives on track 19.
        self.assertEqual(schedule.first_ready_at["a"], 14)
        self.assertEqual(schedule.first_ready_at["c"], 15)
        self.assertEqual(schedule.first_ready_at["b"], 15)
        self.assertEqual(schedule.all_ready_at, 15)
        # Shared block 8 is read exactly once.
        occurrences = [b for step in schedule.steps for b in step.blocks]
        self.assertEqual(occurrences.count(8), 1)

    def test_naive_order_is_worse_than_optimum(self):
        plan = plan_reads(self.drive_map, self.head, self.requests)
        # Following the remapped band first strands the head at the far end.
        worst = plan_for_order(self.drive_map, self.head, self.requests, [19, 18, 0])
        self.assertEqual(worst.total_cost, 26)
        self.assertGreater(worst.total_cost, plan.schedule.total_cost)
        # plan_for_order reproduces the optimal route exactly.
        same = plan_for_order(self.drive_map, self.head, self.requests, [0, 18, 19])
        self.assertEqual(same.total_cost, plan.schedule.total_cost)
        self.assertEqual(same.first_ready_at, plan.schedule.first_ready_at)

    def test_remap_costs_more_than_an_in_place_band(self):
        in_place = DriveMap(geometry=self.drive_map.geometry, zone_width=2)
        self.assertEqual(in_place.resolve_block(8), (2, 0))
        canonical = plan_reads(in_place, self.head, self.requests)
        relocated = plan_reads(self.drive_map, self.head, self.requests)
        self.assertLess(canonical.schedule.total_cost, relocated.schedule.total_cost)


class CostRecomputeTests(unittest.TestCase):
    def test_route_cost_recovered_from_individual_legs(self):
        drive_map = scenario()
        requests = [make_request("a", [8]), make_request("b", [0, 13])]
        head = HeadState(physical_track=2)
        plan = plan_reads(drive_map, head, requests)
        total = 0
        for step in plan.schedule.steps:
            move = step.move
            if move.layer_changed:
                if drive_map.geometry.layer_direction[move.to_layer] == OPPOSITE_DIRECTION:
                    expected_origin = drive_map.geometry.band_start(move.to_layer)
                else:
                    expected_origin = move.from_track - drive_map.geometry.band_start(
                        move.from_layer
                    )
                self.assertEqual(move.seek_origin, expected_origin)
                self.assertEqual(move.switch_cost, SWITCH)
            else:
                self.assertEqual(move.seek_origin, move.from_track)
                self.assertEqual(move.switch_cost, 0)
            self.assertEqual(move.seek_cost, move.distance * SEEK)
            total += move.seek_cost + move.switch_cost
        self.assertEqual(total, plan.schedule.total_cost)

    def test_head_parked_on_relocated_band(self):
        drive_map = scenario()
        requests = [make_request("r", [8, 16])]  # track 18 and track 4
        head = HeadState(physical_track=18)
        plan = plan_reads(drive_map, head, requests)
        self.assertEqual(plan.schedule.steps[0].track, 18)
        self.assertEqual(plan.schedule.steps[0].cost, 0)
        # 18 -> 4: entering layer 0 (same_direction) aligned to 18 - 10 = 8.
        self.assertEqual(plan.schedule.steps[1].move.seek_origin, 8)
        self.assertEqual(plan.schedule.steps[1].move.distance, 4)
        self.assertEqual(plan.schedule.steps[1].cost, 4 + SWITCH)
        self.assertEqual(plan.schedule.total_cost, 8)

    def test_layer_switch_only_when_layer_changes(self):
        drive_map = scenario()
        requests = [make_request("r", [8, 12])]  # both tracks of bad band
        plan = plan_reads(drive_map, HeadState(physical_track=18), requests)
        switches = [s.move.switch_cost for s in plan.schedule.steps]
        self.assertEqual(switches, [0, 0])
        self.assertEqual(plan.schedule.total_cost, 1)


if __name__ == "__main__":
    unittest.main()
