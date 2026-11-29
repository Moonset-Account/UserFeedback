"""Planner correctness: exactness, sharing, readiness, ordering rules."""

import itertools
import random
import unittest

from block_planner import (
    MAX_INDEPENDENT_BLOCKS,
    CostModel,
    DriveGeometry,
    DriveMap,
    HeadState,
    PlanError,
    RequirementError,
    SAME_DIRECTION,
    OPPOSITE_DIRECTION,
    make_request,
    plan_for_order,
    plan_reads,
    required_blocks,
    verify_schedule,
)


def build_geometry(tracks=8, tabs=4, direction=(SAME_DIRECTION, OPPOSITE_DIRECTION), seek=1, switch=4):
    return DriveGeometry(
        tabs_per_track=tabs,
        tracks_per_layer=tracks,
        layer_direction=direction,
        track_seek_cost=seek,
        layer_switch_cost=switch,
    )


def brute_force(drive_map, head, requests):
    """Independent optimum: try every permutation of visited tracks."""
    geometry = drive_map.geometry
    model = CostModel(geometry)
    blocks = required_blocks(requests)
    tracks = sorted({drive_map.resolve_block(b)[0] for b in blocks})
    best = None
    for order in itertools.permutations(tracks):
        previous = head.physical_track
        total = 0
        for track in order:
            total += model.move(previous, track).total
            previous = track
        if best is None or total < best:
            best = total
    return best, tracks


class ExactnessTests(unittest.TestCase):
    def test_matches_brute_force_on_small_random_cases(self):
        rng = random.Random(20261130)
        for trial in range(40):
            geometry = build_geometry(
                tracks=rng.choice([4, 6]),
                tabs=2,
                direction=rng.choice(
                    [
                        (SAME_DIRECTION, OPPOSITE_DIRECTION),
                        (OPPOSITE_DIRECTION, SAME_DIRECTION),
                        (SAME_DIRECTION, SAME_DIRECTION),
                        (OPPOSITE_DIRECTION, OPPOSITE_DIRECTION),
                    ]
                ),
                seek=rng.choice([1, 2, 3]),
                switch=rng.choice([0, 2, 5, 9]),
            )
            drive_map = DriveMap(geometry=geometry, zone_width=2)
            block_count = geometry.total_blocks
            seed = rng.sample(range(block_count), rng.randint(1, 5))
            requests = [make_request("r%d" % i, [b]) for i, b in enumerate(seed)]
            head = HeadState(
                physical_track=rng.choice([None, rng.randrange(geometry.total_tracks)])
            )
            plan = plan_reads(drive_map, head, requests)
            expected, tracks = brute_force(drive_map, head, requests)
            self.assertEqual(plan.schedule.total_cost, expected, "trial %d" % trial)
            self.assertEqual(sorted(plan.schedule.tracks), tracks)
            verify_schedule(plan, drive_map, requests)

    def test_shared_block_is_read_once(self):
        drive_map = DriveMap(geometry=build_geometry(tracks=8, tabs=4), zone_width=2)
        requests = [
            make_request("a", [0, 4]),   # track 0 and track 1
            make_request("b", [4]),      # shares track 1 block
        ]
        plan = plan_reads(drive_map, HeadState(physical_track=0), requests)
        read_tracks = [step.track for step in plan.schedule.steps]
        self.assertEqual(read_tracks, [0, 1])
        self.assertEqual(plan.schedule.first_ready_at["a"], 1)
        self.assertEqual(plan.schedule.first_ready_at["b"], 1)
        verify_schedule(plan, drive_map, requests)

    def test_no_duplicate_track_visits(self):
        drive_map = DriveMap(geometry=build_geometry(tracks=8, tabs=4), zone_width=2)
        # Blocks 0, 4, 8, 12, 16 land on four distinct tracks.
        requests = [make_request("r", [0, 4, 8, 12, 16])]
        plan = plan_reads(drive_map, HeadState(physical_track=3), requests)
        self.assertEqual(sorted(plan.schedule.tracks), [0, 1, 2, 3, 4])
        tracks = [step.track for step in plan.schedule.steps]
        self.assertEqual(len(tracks), len(set(tracks)))

    def test_single_block_is_free_with_unknown_head(self):
        drive_map = DriveMap(geometry=build_geometry(tracks=4), zone_width=2)
        plan = plan_reads(drive_map, HeadState(), [make_request("r", [0])])
        self.assertEqual(plan.schedule.total_cost, 0)


class ReadinessTests(unittest.TestCase):
    def test_ready_time_is_last_block_time(self):
        # One request spanning track 0 and the far end; second request on
        # track 0 only. Routing must finish track 0 first if that is cheaper.
        geometry = build_geometry(tracks=8, tabs=4, seek=1, switch=4)
        drive_map = DriveMap(geometry=geometry, zone_width=2)
        requests = [
            make_request("near", [0]),      # track 0
            make_request("far", [28]),      # track 7
            make_request("span", [0, 28]),  # both
        ]
        plan = plan_reads(drive_map, HeadState(physical_track=0), requests)
        self.assertEqual(plan.schedule.first_ready_at["near"], 0)
        self.assertEqual(plan.schedule.first_ready_at["far"], 7)
        self.assertEqual(plan.schedule.first_ready_at["span"], 7)
        self.assertEqual(plan.schedule.all_ready_at, 7)

    def test_ready_times_are_monotone_and_complete(self):
        geometry = build_geometry(tracks=6, tabs=2)
        drive_map = DriveMap(geometry=geometry, zone_width=2)
        requests = [
            make_request("a", [0, 9]),
            make_request("b", [9]),
            make_request("c", [1, 2, 20]),
        ]
        plan = plan_reads(drive_map, HeadState(physical_track=5), requests)
        schedule = plan.schedule
        for rid, tick in schedule.first_ready_at.items():
            self.assertLessEqual(tick, schedule.all_ready_at)
        self.assertTrue(set(schedule.first_ready_at) == {"a", "b", "c"})
        # request readiness equals cumulative cost of the step completing it
        for step in schedule.steps:
            for rid in step.completes:
                self.assertEqual(schedule.first_ready_at[rid], step.cumulative_cost)

    def test_all_ready_equals_sum_of_legs(self):
        geometry = build_geometry(tracks=8, tabs=4, seek=2, switch=3)
        drive_map = DriveMap(geometry=geometry, zone_width=2)
        requests = [make_request("x", [0, 10, 30]), make_request("y", [12])]
        plan = plan_reads(drive_map, HeadState(physical_track=1), requests)
        self.assertEqual(
            plan.schedule.total_cost,
            sum(step.cost for step in plan.schedule.steps),
        )
        self.assertEqual(plan.schedule.all_ready_at, plan.schedule.total_cost)
        verify_schedule(plan, drive_map, requests)


class DirectionRoutingTests(unittest.TestCase):
    def test_direction_mode_changes_optimal_route_cost(self):
        # Physical track 8 is layer 1 track 0. With zone_width 2 and 4 tabs
        # per track, track 8 starts at logical block 32.
        requests = [make_request("r", [32])]
        head = HeadState(physical_track=5)  # layer 0 track 5
        aligned = DriveMap(
            geometry=build_geometry(
                tracks=8, tabs=4, direction=(SAME_DIRECTION, SAME_DIRECTION), switch=1
            ),
            zone_width=2,
        )
        reversed_map = DriveMap(
            geometry=build_geometry(
                tracks=8, tabs=4, direction=(SAME_DIRECTION, OPPOSITE_DIRECTION), switch=1
            ),
            zone_width=2,
        )
        plan_a = plan_reads(aligned, head, requests)
        plan_r = plan_reads(reversed_map, head, requests)
        # same-direction: entry aligned at track 13, seek 5 + switch 1 = 6
        self.assertEqual(plan_a.schedule.total_cost, 6)
        self.assertEqual(plan_a.schedule.steps[0].move.seek_origin, 13)
        # opposite-direction: entry at band edge 8, seek 0 + switch 1 = 1
        self.assertEqual(plan_r.schedule.total_cost, 1)
        self.assertEqual(plan_r.schedule.steps[0].move.seek_origin, 8)


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.geometry = build_geometry(tracks=4, tabs=2)
        self.drive_map = DriveMap(geometry=self.geometry, zone_width=2)

    def test_block_cap_enforced(self):
        blocks = list(range(MAX_INDEPENDENT_BLOCKS + 1))
        with self.assertRaises(RequirementError):
            plan_reads(self.drive_map, HeadState(), [make_request("r", blocks)])

    def test_custom_cap(self):
        with self.assertRaises(RequirementError):
            plan_reads(
                self.drive_map,
                HeadState(),
                [make_request("r", [0, 1, 2])],
                max_independent_blocks=2,
            )

    def test_invalid_cap(self):
        for value in (0, -1, MAX_INDEPENDENT_BLOCKS + 1, 1.5, True):
            with self.assertRaises(PlanError):
                plan_reads(self.drive_map, HeadState(), [make_request("r", [0])], value)

    def test_duplicate_request_ids(self):
        with self.assertRaises(RequirementError):
            plan_reads(
                self.drive_map,
                HeadState(),
                [make_request("r", [0]), make_request("r", [1])],
            )

    def test_out_of_media_block(self):
        with self.assertRaises(RequirementError):
            plan_reads(self.drive_map, HeadState(), [make_request("r", [99])])

    def test_head_outside_media(self):
        with self.assertRaises(PlanError):
            plan_reads(self.drive_map, HeadState(physical_track=99), [make_request("r", [0])])

    def test_negative_head(self):
        with self.assertRaises(PlanError):
            HeadState(physical_track=-1)

    def test_empty_request_rejected(self):
        with self.assertRaises(RequirementError):
            make_request("r", [])

    def test_repeated_block_rejected(self):
        with self.assertRaises(RequirementError):
            make_request("r", [3, 3])


class PlanForOrderTests(unittest.TestCase):
    def test_explicit_route_matches_optimizer(self):
        geometry = build_geometry(tracks=8, tabs=4, seek=1, switch=4)
        drive_map = DriveMap(geometry=geometry, zone_width=2)
        requests = [make_request("r", [0, 10, 30]), make_request("s", [30])]
        head = HeadState(physical_track=2)
        plan = plan_reads(drive_map, head, requests)
        manual = plan_for_order(drive_map, head, requests, plan.schedule.tracks)
        self.assertEqual(manual.total_cost, plan.schedule.total_cost)
        self.assertEqual(manual.first_ready_at, plan.schedule.first_ready_at)

    def test_explicit_route_must_cover_exactly(self):
        drive_map = DriveMap(geometry=build_geometry(tracks=8, tabs=4), zone_width=2)
        requests = [make_request("r", [0, 10])]
        with self.assertRaises(PlanError):
            plan_for_order(drive_map, HeadState(), requests, [0])
        with self.assertRaises(PlanError):
            plan_for_order(drive_map, HeadState(), requests, [0, 0, 5])

    def test_manual_route_can_be_suboptimal(self):
        geometry = build_geometry(tracks=8, tabs=4, seek=1, switch=4)
        drive_map = DriveMap(geometry=geometry, zone_width=2)
        requests = [make_request("r", [0, 4, 28])]  # tracks 0,1,7
        head = HeadState(physical_track=0)
        optimal = plan_reads(drive_map, head, requests)
        worst = plan_for_order(drive_map, head, requests, [7, 1, 0])
        self.assertLessEqual(optimal.schedule.total_cost, worst.total_cost)


if __name__ == "__main__":
    unittest.main()
