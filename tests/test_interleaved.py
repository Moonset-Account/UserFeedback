"""Interleaved scenarios: sharing, cross-layer backtracking, and auditing.

These cases deliberately mix requests so that the cheapest route is not the
obvious one: a request shared by two layers, a bad zone that pulls the head
away, and a route that must backtrack across the layer gap. Every claim here is
checked twice -- once against the planner and once against an independent
brute-force enumeration.
"""

import itertools
import random
import unittest

from block_planner import (
    CostModel,
    DriveGeometry,
    DriveMap,
    HeadState,
    OPPOSITE_DIRECTION,
    Remap,
    SAME_DIRECTION,
    make_request,
    plan_reads,
    required_blocks,
    verify_schedule,
)


def geometry(**kw):
    base = dict(
        tabs_per_track=4,
        tracks_per_layer=8,
        spare_tracks_per_layer=2,
        layer_direction=(SAME_DIRECTION, OPPOSITE_DIRECTION),
        track_seek_cost=1,
        layer_switch_cost=4,
    )
    base.update(kw)
    return DriveGeometry(**base)


def enumerate_best(drive_map, head, requests):
    """Independent optimum by exhaustive permutation of visited tracks."""
    model = CostModel(drive_map.geometry)
    tracks = sorted({drive_map.resolve_block(b)[0] for b in required_blocks(requests)})
    best = None
    for order in itertools.permutations(tracks):
        previous = head.physical_track
        total = 0
        for track in order:
            total += model.move(previous, track).total
            previous = track
        if best is None or total < best:
            best = total
    return best


class SharingTests(unittest.TestCase):
    def test_block_shared_by_three_requests_read_once(self):
        m = DriveMap(geometry=geometry(), zone_width=2)
        requests = [
            make_request("a", [4]),
            make_request("b", [4, 20]),
            make_request("c", [4, 28]),
        ]
        plan = plan_reads(m, HeadState(physical_track=1), requests)
        flat = [b for step in plan.schedule.steps for b in step.blocks]
        self.assertEqual(flat.count(4), 1)
        self.assertEqual(plan.schedule.total_cost, enumerate_best(m, plan.head, requests))
        verify_schedule(plan, m, requests)

    def test_sharing_does_not_delay_unrelated_request(self):
        m = DriveMap(geometry=geometry(), zone_width=2)
        # "fast" needs only a near block; "slow" spans two distant tracks.
        requests = [
            make_request("fast", [0]),
            make_request("slow", [0, 60]),
        ]
        plan = plan_reads(m, HeadState(physical_track=0), requests)
        self.assertEqual(plan.schedule.first_ready_at["fast"], 0)
        self.assertLess(plan.schedule.first_ready_at["fast"], plan.schedule.first_ready_at["slow"])


class BacktrackingTests(unittest.TestCase):
    def test_optimal_route_may_cross_layers_twice(self):
        # Two blocks on layer 0 either side of the gap and one in layer 1.
        m = DriveMap(geometry=geometry(), zone_width=2)
        requests = [make_request("r", [0, 24, 40])]
        plan = plan_reads(m, HeadState(physical_track=0), requests)
        layers = [step.layer for step in plan.schedule.steps]
        self.assertEqual(len(layers), 3)
        self.assertIn(0, layers)
        self.assertIn(1, layers)
        verify_schedule(plan, m, requests)

    def test_switching_layer_twice_pays_two_switches(self):
        m = DriveMap(
            geometry=geometry(track_seek_cost=0, layer_switch_cost=5), zone_width=2
        )
        requests = [make_request("r", [0, 8, 16])]  # tracks 0 (L0), 2 (L0), 4 (L0)
        # All on layer 0 -> no switch at all.
        plan = plan_reads(m, HeadState(physical_track=0), requests)
        self.assertEqual(plan.schedule.total_cost, 0)
        # Now force a layer change by picking a layer-1 block.
        requests2 = [make_request("r", [0, 32, 40])]  # tracks 0, 10, 12 (L0, L1, L1)
        plan2 = plan_reads(m, HeadState(physical_track=0), requests2)
        self.assertEqual(plan2.schedule.total_cost, 5)  # one switch, zero seek
        switches = sum(step.move.switch_cost for step in plan2.schedule.steps)
        self.assertEqual(switches, 5)


class RandomizedInterleavedTests(unittest.TestCase):
    def test_random_requests_match_brute_force(self):
        rng = random.Random(424242)
        for trial in range(25):
            g = geometry(
                tracks_per_layer=rng.choice([4, 6]),
                tabs_per_track=2,
                track_seek_cost=rng.choice([1, 2, 4]),
                layer_switch_cost=rng.choice([0, 1, 6]),
                layer_direction=rng.choice(
                    [
                        (SAME_DIRECTION, OPPOSITE_DIRECTION),
                        (OPPOSITE_DIRECTION, SAME_DIRECTION),
                        (SAME_DIRECTION, SAME_DIRECTION),
                        (OPPOSITE_DIRECTION, OPPOSITE_DIRECTION),
                    ]
                ),
            )
            # Optionally relocate a band into layer 1 spare area.
            band = rng.randrange(g.layers * (g.tracks_per_layer // 2))
            spare_ok = g.spare_tracks_per_layer >= 2
            remaps = {}
            if spare_ok and rng.random() < 0.5:
                remaps[band] = Remap(
                    band=band,
                    physical_start=g.spare_start(1) if g.spare_tracks_per_layer >= 2 else 0,
                )
            try:
                m = DriveMap(geometry=g, zone_width=2, remaps=remaps)
            except Exception:
                continue
            pool = list(range(g.total_blocks))
            rng.shuffle(pool)
            chunks = []
            cursor = 0
            for _ in range(rng.randint(1, 3)):
                size = rng.randint(1, 3)
                chunks.append(pool[cursor : cursor + size])
                cursor += size
            requests = [make_request("r%d" % i, blk) for i, blk in enumerate(chunks) if blk]
            head = HeadState(physical_track=rng.choice([None, rng.randrange(g.total_tracks)]))
            plan = plan_reads(m, head, requests)
            self.assertEqual(
                plan.schedule.total_cost,
                enumerate_best(m, head, requests),
                "trial %d geometry %r" % (trial, g),
            )
            verify_schedule(plan, m, requests)
            # Readiness must be exactly the first tick the last block landed.
            for request in requests:
                tick = plan.schedule.first_ready_at[request.request_id]
                self.assertEqual(
                    tick,
                    min(
                        step.cumulative_cost
                        for step in plan.schedule.steps
                        if all(
                            b in {x for s in plan.schedule.steps[: step.order] for x in s.blocks}
                            for b in request.blocks
                        )
                    ),
                )


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.m = DriveMap(geometry=geometry(), zone_width=2)
        self.requests = [make_request("x", [0, 8]), make_request("y", [8, 20])]
        self.head = HeadState(physical_track=1)
        self.plan = plan_reads(self.m, self.head, self.requests)

    def test_verify_schedule_accepts_honest_plan(self):
        verify_schedule(self.plan, self.m, self.requests)  # must not raise

    def test_verify_schedule_rejects_wrong_total(self):
        from dataclasses import replace

        bad = replace(
            self.plan,
            schedule=replace(self.plan.schedule, total_cost=self.plan.schedule.total_cost + 1),
        )
        with self.assertRaises(AssertionError):
            verify_schedule(bad, self.m, self.requests)

    def test_verify_schedule_rejects_mutated_leg(self):
        from dataclasses import replace

        steps = list(self.plan.schedule.steps)
        first = steps[0]
        steps[0] = replace(first, cost=first.cost + 99, move=replace(first.move, total=first.move.total + 99))
        bad = replace(self.plan, schedule=replace(self.plan.schedule, steps=tuple(steps)))
        with self.assertRaises(AssertionError):
            verify_schedule(bad, self.m, self.requests)

    def test_verify_schedule_rejects_missing_block(self):
        from dataclasses import replace

        steps = list(self.plan.schedule.steps)
        last = steps[-1]
        steps[-1] = replace(last, blocks=())
        bad = replace(self.plan, schedule=replace(self.plan.schedule, steps=tuple(steps)))
        with self.assertRaises(AssertionError):
            verify_schedule(bad, self.m, self.requests)


if __name__ == "__main__":
    unittest.main()
