"""Tests for the offline placement engine (fully synthetic data).

Geometry used throughout:
    line size 8 B, normal page 8 B (one line), huge page 32 B (4 frames),
    two LLC slices, 16 sets each (see tests.test_cache.make_topology).

Single-line frame footprint table (line_word = base // 8):
    base  0 (w0): {(0,0),(1,0)}      base 24 (w3): {(0,2),(1,2)}
    base  8 (w1): {(0,0),(1,0)}      base 32 (w4): {(0,4),(1,0)}
    base 16 (w2): {(0,2),(1,2)}      base 40 (w5): {(0,4),(1,0)}
    base 48 (w6): {(0,6),(1,2)}      base 56 (w7): {(0,6),(1,2)}
Huge window base 0 (words 0..3) covers {(0,0),(0,2),(1,0),(1,2)}.
Huge window base 32 (words 4..7) covers {(0,4),(0,6),(1,0),(1,2)}.
Slice 1 has only two set classes (even words -> 0/2), so three pairwise
distrusting single-frame groups need a dedicated check below.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cache_placement import (
    ConflictCore,
    Frame,
    ImagePolicy,
    PAGE_HUGE,
    PAGE_NORMAL,
    PageRequest,
    PlacementReport,
    PlannerConfig,
    solve,
)
from tests.test_cache import make_topology


def frames(bases, images=None):
    images = images or {}
    return tuple(
        Frame(frame_id=f"f{b}", base=b, size=8,
              shared_image=images.get(b))
        for b in bases
    )


def normal(rid, group, fixed=None, image=None):
    return PageRequest(rid, group, PAGE_NORMAL, 1, fixed_frame=fixed, image=image)


def huge(rid, group, fixed=None, image=None):
    return PageRequest(rid, group, PAGE_HUGE, 4, fixed_frame=fixed, image=image)


def config(frames_, requests, policies=(), huge_size=32):
    return PlannerConfig(
        topology=make_topology(),
        frames=frames_,
        requests=tuple(requests),
        image_policies=tuple(policies),
        normal_page_size=8,
        huge_page_size=huge_size,
    )


def placement_of(report, rid):
    return next(p for p in report.placements if p.request_id == rid)


class BasicPlacementTests(unittest.TestCase):
    def test_two_distrusting_groups_get_disjoint_sets(self):
        # w2 at 16: {(0,2),(1,2)}; w4 at 32: {(0,4),(1,0)} -> disjoint.
        cfg = config(frames([16, 32]),
                     [normal("r1", "G1"), normal("r2", "G2")])
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        chosen = {p.request_id: p.frame_ids[0] for p in rep.placements}
        self.assertEqual(set(chosen.values()), {"f16", "f32"})
        g1 = set(placement_of(rep, "r1").footprint_pairs)
        g2 = set(placement_of(rep, "r2").footprint_pairs)
        self.assertFalse(g1 & g2)
        self.assertEqual(rep.intersections, ())

    def test_conflict_on_single_overlapping_pair(self):
        # w0 and w1 (bases 0 and 8) map to identical sets on both slices.
        cfg = config(frames([0, 8]),
                     [normal("r1", "G1"), normal("r2", "G2")])
        rep = solve(cfg)
        self.assertFalse(rep.feasible)
        self.assertIsInstance(rep.conflict, ConflictCore)
        self.assertEqual(rep.conflict.reason, "set_conflict")
        self.assertEqual(set(rep.conflict.request_ids), {"r1", "r2"})
        self.assertIn(("r1", "r2"), rep.conflict.exclusive_pairs)
        self.assertTrue(rep.conflict.minimal_verified)

    def test_trusting_groups_share_image_frame(self):
        fs = frames([16], images={16: "imgX"})
        policies = (ImagePolicy("imgX", ("G1", "G2")),)
        cfg = config(fs,
                     [normal("r1", "G1", image="imgX"),
                      normal("r2", "G2", image="imgX")],
                     policies=policies)
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        self.assertEqual(placement_of(rep, "r1").frame_ids, ("f16",))
        self.assertEqual(placement_of(rep, "r2").frame_ids, ("f16",))
        # Intersection is reported with concrete witnesses, but allowed.
        self.assertEqual(len(rep.intersections), 1)
        inter = rep.intersections[0]
        self.assertEqual(inter.shared_sets, ((0, 2), (1, 2)))
        for w in inter.witnesses:
            self.assertEqual(
                cfg.topology.set_index(w.address_a, w.slice_id), w.set_id)
            self.assertEqual(
                cfg.topology.set_index(w.address_b, w.slice_id), w.set_id)

    def test_fixed_request_pinned_to_named_frame(self):
        cfg = config(frames([16, 32]),
                     [normal("r1", "G1", fixed="f32"),
                      normal("r2", "G2")])
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        self.assertEqual(placement_of(rep, "r1").frame_ids, ("f32",))
        self.assertEqual(placement_of(rep, "r2").frame_ids, ("f16",))

    def test_fixed_conflict_produces_two_request_core(self):
        # bases 0 and 8: both map to {(0,0),(1,0)} -> hard collision.
        cfg = config(frames([0, 8]),
                     [normal("r1", "G1", fixed="f0"),
                      normal("r2", "G2", fixed="f8")])
        rep = solve(cfg)
        self.assertFalse(rep.feasible)
        self.assertEqual(set(rep.conflict.request_ids), {"r1", "r2"})
        self.assertTrue(rep.conflict.minimal_verified)


class HugePageTests(unittest.TestCase):
    def test_huge_request_retains_aligned_window(self):
        fs = frames([0, 8, 16, 24])
        cfg = config(fs, [huge("h1", "G1")])
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        p = placement_of(rep, "h1")
        self.assertEqual(p.frame_ids, ("f0", "f8", "f16", "f24"))
        self.assertTrue(p.retained_huge)
        self.assertFalse(p.degraded_huge)
        self.assertEqual(rep.retained_huge_pages, 1)
        # Window (words 0..3) covers s0 {0,2} and s1 {0,2}.
        self.assertEqual(set(p.footprint_pairs),
                         {(0, 0), (0, 2), (1, 0), (1, 2)})

    def test_unaligned_pool_degrades_huge_page_to_four_frames(self):
        # Frames 8..32 are contiguous but no aligned window start
        # (base % 32 == 0) exists, so the huge request must degrade.
        fs = frames([8, 16, 24, 32])
        cfg = config(fs, [huge("h1", "G1")])
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        p = placement_of(rep, "h1")
        self.assertFalse(p.retained_huge)
        self.assertTrue(p.degraded_huge)
        self.assertEqual(len(p.frame_ids), 4)
        self.assertEqual(len(set(p.frame_ids)), 4)
        self.assertEqual(rep.retained_huge_pages, 0)

    def test_huge_blocks_distrusting_normal_but_trusting_overlap_allowed(self):
        fs = frames([0, 8, 16, 24, 32])
        cfg = config(fs, [huge("h1", "G1"), normal("n1", "G2")])
        rep = solve(cfg)
        # The huge window covers every set, so a distrusting normal request
        # has nowhere to go.
        self.assertFalse(rep.feasible)
        policies = (ImagePolicy("imgX", ("G1", "G2")),)
        cfg2 = PlannerConfig(
            topology=make_topology(), frames=fs,
            requests=(huge("h1", "G1"), normal("n1", "G2")),
            image_policies=policies, normal_page_size=8, huge_page_size=32,
        )
        rep2 = solve(cfg2)
        self.assertTrue(rep2.feasible)
        self.assertEqual(rep2.retained_huge_pages, 1)

    def test_competing_huge_requests_maximise_retained(self):
        # Two 64 B huge pages (eight 8 B frames each).  The topology only keys
        # on line-word bit3 (mask 8 on both slices), so window A (words 0..7)
        # maps to set 0 and window B (words 8..15) to set 8 on every slice:
        # the two naturally aligned windows have fully disjoint footprints.
        from cache_placement import CacheTopology, SliceFormula
        topo = CacheTopology(
            line_size=8, sets_per_slice=16,
            slices=(SliceFormula(0, (0b1000,)),
                    SliceFormula(1, (0b1000,))),
        )
        fs = tuple(Frame(f"f{i}", 8 * i, 8) for i in range(16))
        cfg = PlannerConfig(
            topology=topo, frames=fs,
            requests=(huge("h1", "G1"), huge("h2", "G2")),
            normal_page_size=8, huge_page_size=64,
        )
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        self.assertEqual(rep.retained_huge_pages, 2)
        window_a = tuple(f"f{i}" for i in range(8))
        window_b = tuple(f"f{i}" for i in range(8, 16))
        got = {placement_of(rep, "h1").frame_ids,
               placement_of(rep, "h2").frame_ids}
        self.assertEqual(got, {window_a, window_b})
        # The two retained windows must occupy disjoint LLC pairs.
        p1 = set(placement_of(rep, "h1").footprint_pairs)
        p2 = set(placement_of(rep, "h2").footprint_pairs)
        self.assertFalse(p1 & p2)

    def test_partial_capacity_forces_infeasible_minimal_core(self):
        # One aligned window (base 0) exists.  A second distrusting huge
        # request cannot be retained (no second aligned window); degraded, its
        # only spare frames are 32/40 whose sets {(0,4),(1,0)} and
        # {(0,4),(1,0)} still collide with the first window on (1,0).
        fs = frames([0, 8, 16, 24, 32, 40])
        cfg = config(fs, [huge("h1", "G1"), huge("h2", "G2")])
        rep = solve(cfg)
        self.assertFalse(rep.feasible)
        self.assertEqual(set(rep.conflict.request_ids), {"h1", "h2"})
        self.assertTrue(rep.conflict.minimal_verified)

    def test_fixed_huge_pinned_to_window(self):
        fs = frames([0, 8, 16, 24])
        cfg = config(fs, [huge("h1", "G1", fixed="f0")])
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        self.assertTrue(placement_of(rep, "h1").retained_huge)
        # Pinning to a base that cannot start an aligned window: no moves.
        cfg_bad = config(fs, [huge("h1", "G1", fixed="f8")])
        rep_bad = solve(cfg_bad)
        self.assertFalse(rep_bad.feasible)
        self.assertEqual(rep_bad.conflict.request_ids, ("h1",))


class SharedImageTests(unittest.TestCase):
    def test_image_request_cannot_use_private_frame(self):
        fs = frames([16])  # private only
        policies = (ImagePolicy("imgX", ("G1",)),)
        cfg = config(fs, [normal("r1", "G1", image="imgX")], policies=policies)
        rep = solve(cfg)
        self.assertFalse(rep.feasible)
        self.assertEqual(rep.conflict.reason, "frame_capacity")
        self.assertEqual(rep.conflict.request_ids, ("r1",))

    def test_registered_frame_carries_only_its_declared_image(self):
        fs = frames([16], images={16: "imgX"})
        policies = (ImagePolicy("imgX", ("G1",)), ImagePolicy("imgY", ("G1",)))
        cfg = config(fs, [normal("r1", "G1", image="imgY")], policies=policies)
        rep = solve(cfg)
        self.assertFalse(rep.feasible)
        self.assertEqual(rep.conflict.reason, "frame_capacity")

    def test_image_groups_outside_policy_rejected_at_validation(self):
        fs = frames([16], images={16: "imgX"})
        policies = (ImagePolicy("imgX", ("G9",)),)
        cfg = config(fs, [normal("r1", "G1", image="imgX")], policies=policies)
        with self.assertRaises(ValueError):
            solve(cfg)

    def test_shared_image_huge_and_normal_interleave(self):
        fs = frames([0, 8, 16, 24],
                    images={b: "imgX" for b in (0, 8, 16, 24)})
        policies = (ImagePolicy("imgX", ("G1", "G2")),)
        cfg = config(fs,
                     [huge("h1", "G1", image="imgX"),
                      normal("n1", "G2", image="imgX")],
                     policies=policies)
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        self.assertTrue(placement_of(rep, "h1").retained_huge)
        # The normal request reuses one of the image frames.
        nframe = placement_of(rep, "n1").frame_ids[0]
        self.assertIn(nframe, placement_of(rep, "h1").frame_ids)
        self.assertEqual(len(rep.intersections), 1)


class InterleavingAndWitnessTests(unittest.TestCase):
    def test_mixed_interleaved_requests_three_groups_disjoint(self):
        # Dedicated topology: each slice XORs two even line-word bits, giving
        # three distinct set values for line words 0, 4, 12 and no shared
        # (slice, set) pair between any two of the three frames:
        #   w0 -> s0 0,        s1 0
        #   w4 -> s0 4,        s1 4
        #   w12 -> s0 (4^8)=12, s1 (8^4)=12
        from cache_placement import CacheTopology, SliceFormula
        topo3 = CacheTopology(
            line_size=8, sets_per_slice=16,
            slices=(SliceFormula(0, (0b100, 0b1000)),
                    SliceFormula(1, (0b1000, 0b100))),
        )
        # bases: word*line_size -> 0, 32 (w4), 96 (w12)
        fs = (Frame("f0", 0, 8), Frame("f32", 32, 8), Frame("f96", 96, 8))
        cfg = PlannerConfig(
            topology=topo3, frames=fs,
            requests=(normal("r1", "G1"), normal("r2", "G2"),
                      normal("r3", "G3")),
            normal_page_size=8, huge_page_size=32,
        )
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        used = {p.request_id: p.frame_ids[0] for p in rep.placements}
        self.assertEqual(set(used.values()), {"f0", "f32", "f96"})
        footprints = [set(p.footprint_pairs) for p in rep.placements]
        for i in range(3):
            for j in range(i + 1, 3):
                self.assertFalse(footprints[i] & footprints[j])
        self.assertEqual(rep.intersections, ())

    def test_frame_shortage_core_is_independently_reverified(self):
        # Two distrusting requests, ONE private frame: the relaxed run (set
        # isolation off) still cannot place both, so the reason is capacity.
        fs = frames([16])
        requests = [normal("r1", "G1"), normal("r2", "G2")]
        rep = solve(config(fs, requests))
        self.assertFalse(rep.feasible)
        self.assertTrue(rep.conflict.minimal_verified)
        self.assertEqual(rep.conflict.reason, "frame_capacity")
        self.assertEqual(set(rep.conflict.request_ids), {"r1", "r2"})

    def test_head_colour_never_replaces_footprint_judgement(self):
        # Bases 0 and 8 have IDENTICAL head sets {s0:0,s1:0}; their one-line
        # footprints are also identical here, so distrusting groups conflict --
        # the head colour alone would not distinguish them, and indeed the full
        # footprint judgement rejects the placement.
        cfg = config(frames([0, 8]),
                     [normal("r1", "G1"), normal("r2", "G2")])
        self.assertEqual(cfg.topology.head_sets(0),
                         cfg.topology.head_sets(8))
        rep = solve(cfg)
        self.assertFalse(rep.feasible)
        self.assertEqual(set(rep.conflict.request_ids), {"r1", "r2"})

    def test_different_head_colours_can_still_collide_on_interior_set(self):
        # Bases 0 and 32 have different head sets ({0,0} vs {4,0}), yet two
        # 16 B frames collide on (slice1, set0): head colour difference does
        # not imply disjointness.
        topo = make_topology()
        custom_frames = (Frame("a", 0, 16), Frame("b", 32, 16))
        cfg = PlannerConfig(
            topology=topo, frames=custom_frames,
            requests=(normal("r1", "G1"), normal("r2", "G2")),
            normal_page_size=16, huge_page_size=64,
        )
        self.assertNotEqual(topo.head_sets(0), topo.head_sets(32))
        rep = solve(cfg)
        self.assertFalse(rep.feasible)
        self.assertEqual(set(rep.conflict.request_ids), {"r1", "r2"})
        self.assertIn(("r1", "r2"), rep.conflict.exclusive_pairs)
        # Direct witness materialisation through the topology API.
        witnesses = topo.witness_lines(0, 16, 32, 16)
        self.assertEqual({(w.slice_id, w.set_id) for w in witnesses}, {(1, 0)})
        for w in witnesses:
            self.assertEqual(topo.set_index(w.address_a, w.slice_id), w.set_id)
            self.assertEqual(topo.set_index(w.address_b, w.slice_id), w.set_id)

    def test_report_group_sets_match_full_recomputation(self):
        fs = frames([16, 32])
        cfg = config(fs, [normal("r1", "G1"), normal("r2", "G2")])
        rep = solve(cfg)
        self.assertIsInstance(rep, PlacementReport)
        for group, slices in rep.group_sets.items():
            rebuilt = set()
            for p in rep.placements:
                if p.group_id != group:
                    continue
                rebuilt.update(p.footprint_pairs)
            flat = {(sl, st) for sl, sts in slices.items() for st in sts}
            self.assertEqual(flat, rebuilt)


class BoundaryTests(unittest.TestCase):
    def test_twenty_four_frame_limit_and_full_capacity(self):
        # 24 private frames consumed by 24 requests of ONE group: set overlap
        # inside a group is always legal, so this exercises the frame-count
        # ceiling and full-capacity assignment rather than set isolation.
        bases = [8 * i for i in range(24)]
        fs = frames(bases)
        requests = [normal(f"r{i}", "G1") for i in range(24)]
        cfg = config(fs, requests)
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        self.assertEqual(rep.candidate_frames, 24)
        self.assertEqual(len(rep.placements), 24)
        assigned = {fid for p in rep.placements for fid in p.frame_ids}
        self.assertEqual(len(assigned), 24)

    def test_twenty_four_frames_realistic_geometry_smoke(self):
        # 4 KB normal frames, 2 MB huge pages (512 slots), line 64 B: the
        # documented production-shaped geometry on the 24-frame ceiling.
        # All four requests belong to one group, so set overlap is legal and
        # the run exercises the frame ceiling rather than isolation.
        from cache_placement import CacheTopology, SliceFormula
        topo = CacheTopology(
            line_size=64, sets_per_slice=16,
            slices=(SliceFormula(0, (0x1, 0x2)),
                    SliceFormula(1, (0x2, 0x4))),
        )
        fs = tuple(Frame(f"f{i}", 4096 * i, 4096) for i in range(24))
        requests = (normal("r1", "G1"), normal("r2", "G1"),
                    normal("r3", "G1"), normal("r4", "G1"))
        cfg = PlannerConfig(topo, fs, requests, normal_page_size=4096,
                            huge_page_size=2 * 1024 * 1024)
        rep = solve(cfg)
        self.assertTrue(rep.feasible)
        self.assertEqual(len(rep.placements), 4)

    def test_more_than_twenty_four_frames_rejected(self):
        fs = frames([8 * i for i in range(25)])
        cfg = config(fs, [normal("r0", "G0")])
        with self.assertRaises(ValueError):
            solve(cfg)

    def test_empty_requests_is_trivially_feasible(self):
        rep = solve(config(frames([8]), []))
        self.assertTrue(rep.feasible)
        self.assertEqual(rep.placements, ())
        self.assertEqual(rep.retained_huge_pages, 0)

    def test_overlapping_physical_frames_rejected(self):
        bad = (Frame("a", 0, 8), Frame("b", 4, 8))
        cfg = config(bad, [normal("r1", "G1")])
        with self.assertRaises(ValueError):
            solve(cfg)

    def test_duplicate_ids_and_bad_geometry_rejected(self):
        with self.assertRaises(ValueError):
            solve(config((Frame("a", 0, 8), Frame("a", 8, 8)),
                         [normal("r1", "G1")]))
        from cache_placement import CacheTopology, SliceFormula
        topo = CacheTopology(64, 8, (SliceFormula(0, (1,)),))
        # Frame size (64) differs from declared normal_page_size (8).
        with self.assertRaises(ValueError):
            solve(PlannerConfig(
                topology=topo, frames=(Frame("a", 0, 64),),
                requests=(normal("r1", "G1"),),
                normal_page_size=8, huge_page_size=32))
        # normal_page_size not a multiple of the line size (checked in solve).
        with self.assertRaises(ValueError):
            solve(PlannerConfig(
                topology=topo, frames=(Frame("a", 0, 12),),
                requests=(normal("r1", "G1"),),
                normal_page_size=12, huge_page_size=36))

    def test_deterministic_report_across_runs(self):
        # Same group -> always feasible, footprint overlap legal; two runs
        # must produce byte-identical serialised reports.
        fs = frames([0, 16, 32, 48])
        requests = [normal("r1", "G1"), normal("r2", "G1"),
                    normal("r3", "G1"), normal("r4", "G1")]
        cfg = config(fs, requests)
        first = solve(cfg).to_dict()
        second = solve(cfg).to_dict()
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
