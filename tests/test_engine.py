"""Model and engine unit tests: geometry, placement, shrink, alignment."""

import _bootstrap  # noqa: F401  (sys.path setup, must precede package imports)

import unittest

from slab_alloc.engine import (
    InfeasibleTrace,
    inspect_free_space,
    replay_and_verify,
    simulate,
    validate_trace,
)
from slab_alloc.model import (
    Allocation,
    Free,
    Segment,
    SizeClass,
    alloc,
    free,
)

from scenarios import (
    PAGE_SIZE,
    TRACE_ALIGN,
    TRACE_REUSE,
    TRACE_SHRINK,
    TRACE_TWO_WIDTHS,
    classes,
)


class ModelValidationTests(unittest.TestCase):
    def test_size_class_validation(self):
        with self.assertRaises(ValueError):
            SizeClass(0, 1)
        with self.assertRaises(ValueError):
            SizeClass(8, 0)

    def test_allocation_validation(self):
        with self.assertRaises(ValueError):
            Allocation("x", 0)
        with self.assertRaises(ValueError):
            Allocation("x", 8, alignment=3)  # not a power of two
        with self.assertRaises(ValueError):
            Allocation("x", 8, alignment=0)

    def test_trace_validation_double_alloc_and_bad_free(self):
        with self.assertRaises(ValueError):
            validate_trace([alloc("a", 8), alloc("a", 8)])
        with self.assertRaises(ValueError):
            validate_trace([free("ghost")])

    def test_trace_allocation_cap_is_twelve(self):
        trace = [alloc(f"o{i}", 8) for i in range(13)]
        with self.assertRaises(ValueError):
            validate_trace(trace)
        # Exactly twelve is accepted.
        validate_trace([alloc(f"o{i}", 8) for i in range(12)])


class SingleClassTests(unittest.TestCase):
    def setUp(self):
        self.cls = classes([(8, 1)])  # 8 slots of 8 bytes per 64-byte page

    def test_places_contiguous_slots_and_reuses_freed_slot(self):
        sched = simulate(TRACE_REUSE, self.cls, PAGE_SIZE)
        replay_and_verify(TRACE_REUSE, sched, self.cls, PAGE_SIZE)
        self.assertEqual(sched.peak_pages, 1)
        self.assertEqual(sched.addresses["a"], 0)
        self.assertEqual(sched.addresses["b"], 8)
        self.assertEqual(sched.addresses["c"], 16)
        # d must take the slot a vacated; the address stays stable while live.
        self.assertEqual(sched.addresses["d"], sched.addresses["a"])
        self.assertEqual(sched.segment_by_alloc["d"],
                         sched.segment_by_alloc["a"])
        # One segment served all four allocations over time.
        self.assertEqual(len(sched.segments), 1)

    def test_addresses_remain_stable_until_free(self):
        trace = [alloc("a", 8), alloc("b", 8), free("b"),
                 alloc("c", 8), free("a"), free("c")]
        sched = simulate(trace, self.cls, PAGE_SIZE)
        replay_and_verify(trace, sched, self.cls, PAGE_SIZE)
        self.assertEqual(sched.addresses["a"], 0)
        self.assertEqual(sched.addresses["c"], sched.addresses["b"])

    def test_drain_returns_segment_and_tail_shrinks(self):
        sched = simulate(TRACE_SHRINK, self.cls, PAGE_SIZE)
        replay_and_verify(TRACE_SHRINK, sched, self.cls, PAGE_SIZE)
        self.assertEqual(sched.peak_pages, 1)
        # The first segment is returned at event 3 (after freeing b); the
        # replacement segment reuses page 0.
        self.assertIn((3, 0), sched.returns)
        seg0 = sched.segments[0]
        seg1 = sched.segments[1]
        self.assertEqual((seg0.start_page, seg0.end_page), (0, 1))
        self.assertEqual((seg1.start_page, seg1.end_page), (0, 1))
        self.assertEqual(sched.addresses["c"], 0)

    def test_empty_trace(self):
        sched = simulate([], self.cls, PAGE_SIZE)
        self.assertEqual(sched.peak_pages, 0)
        self.assertEqual(sched.peak_page_index, -1)
        self.assertEqual(sched.addresses, {})

    def test_historical_peak_survives_later_shrink(self):
        # Fill the first 8-slot segment, open a second one, then drain
        # everything and re-allocate at page 0: the peak is the highest tail
        # page number *ever* reached (2), not the final tail (1).
        trace = [alloc(chr(ord("a") + i), 8) for i in range(8)]
        trace += [alloc("i", 8), alloc("j", 8)]
        trace += [free(chr(ord("a") + i)) for i in range(8)]
        trace += [free("i"), free("j")]
        trace += [alloc("k", 8), free("k")]
        sched = simulate(trace, self.cls, PAGE_SIZE)
        replay_and_verify(trace, sched, self.cls, PAGE_SIZE)
        self.assertEqual(sched.peak_pages, 2)
        self.assertEqual(sched.peak_page_index, 1)
        # After full shrink the replacement segment reuses page zero.
        self.assertEqual(sched.addresses["k"], 0)

    def test_object_too_big_is_infeasible(self):
        with self.assertRaises(InfeasibleTrace):
            simulate([alloc("big", 128)], self.cls, PAGE_SIZE)

    def test_duplicate_slot_sizes_rejected(self):
        with self.assertRaises(ValueError):
            simulate(TRACE_REUSE,
                     (SizeClass(8, 1), SizeClass(8, 2)), PAGE_SIZE)


class AlignmentTests(unittest.TestCase):
    def test_alignment_skips_odd_slots_and_reuses_aligned_one(self):
        cls = classes([(8, 1)])  # slots at 0,8,16,...; 16-align needs even idx
        sched = simulate(TRACE_ALIGN, cls, PAGE_SIZE)
        replay_and_verify(TRACE_ALIGN, sched, cls, PAGE_SIZE)
        for obj in ("a", "b", "c", "d", "e"):
            self.assertEqual(sched.addresses[obj] % 16, 0)
        # Only even slot indices are usable: a,b,c,d occupy 0,2,4,6.
        self.assertEqual(
            [sched.segment_by_alloc[o][1] for o in ("a", "b", "c", "d")],
            [0, 2, 4, 6],
        )
        # e reuses b's slot index 2 after b is freed.
        self.assertEqual(sched.segment_by_alloc["e"][1], 2)

    def test_alignment_straddling_segment_boundary(self):
        # A 16-byte-aligned 8-byte object in a segment starting at page 1
        # (address 64) is fine at slot 0; but slot 1 (address 72) is not.
        cls = classes([(8, 1)])
        trace = [alloc("a", 8),
                 alloc("aligned", 8, alignment=16),
                 free("a"), free("aligned")]
        sched = simulate(trace, cls, PAGE_SIZE)
        replay_and_verify(trace, sched, cls, PAGE_SIZE)
        self.assertEqual(sched.addresses["aligned"] % 16, 0)

    def test_alignment_larger_than_page_is_infeasible(self):
        cls = classes([(8, 1)])
        with self.assertRaises(InfeasibleTrace):
            simulate([alloc("x", 8, alignment=128)], cls, PAGE_SIZE)


class MultiClassTests(unittest.TestCase):
    def test_two_widths_keep_classes_on_dedicated_segments(self):
        cls = classes([(8, 1), (16, 1)])
        sched = simulate(TRACE_TWO_WIDTHS, cls, PAGE_SIZE)
        replay_and_verify(TRACE_TWO_WIDTHS, sched, cls, PAGE_SIZE)
        # Class isolation: every segment serves exactly one slot width.  The
        # full 16-byte segment cannot host the 8-byte objects.
        width_by_seg = {sid: seg.slot_size
                        for sid, seg in sched.segments.items()}
        seg_a = sched.segment_by_alloc["a"][0]
        seg_c = sched.segment_by_alloc["c"][0]
        seg_b0 = sched.segment_by_alloc["b0"][0]
        self.assertEqual(width_by_seg[seg_a], 8)
        self.assertEqual(width_by_seg[seg_c], 8)
        self.assertEqual(width_by_seg[seg_b0], 16)
        self.assertNotIn(seg_b0, {seg_a, seg_c})
        self.assertEqual(seg_a, seg_c)  # the two 8-byte objects share a seg
        # Two single-page segments, packed or sequential, never exceed a
        # two-page high-water mark.
        self.assertLessEqual(sched.peak_pages, 2)

    def test_partial_final_slot_is_wasted_not_used(self):
        # 3 slots of 20 bytes = 60 bytes; the trailing 4 bytes are unusable.
        cls = (SizeClass(20, 1),)
        trace = [alloc(f"o{i}", 20) for i in range(4)]
        sched = simulate(trace, cls, PAGE_SIZE)
        replay_and_verify(trace, sched, cls, PAGE_SIZE)
        # First segment holds three objects; the fourth forces a new segment.
        self.assertEqual(sched.peak_pages, 2)
        cap = PAGE_SIZE // 20
        self.assertEqual(cap, 3)
        distinct = {sid for sid, _ in sched.segment_by_alloc.values()}
        self.assertEqual(len(distinct), 2)

    def test_cumulative_waste_accounting(self):
        cls = classes([(16, 1)])
        trace = [alloc("a", 8), alloc("b", 12), free("a"), free("b")]
        sched = simulate(trace, cls, PAGE_SIZE)
        replay_and_verify(trace, sched, cls, PAGE_SIZE)
        self.assertEqual(sched.cumulative_slot_waste, (16 - 8) + (16 - 12))

    def test_interleaved_classes_reuse_their_own_holes(self):
        cls = classes([(8, 1), (16, 1)])
        trace = [
            alloc("a", 8), alloc("b", 16),
            free("a"), free("b"),           # the segment drains and returns
            alloc("c", 8), alloc("d", 16),   # restarts at low pages
            free("c"), free("d"),
        ]
        sched = simulate(trace, cls, PAGE_SIZE)
        replay_and_verify(trace, sched, cls, PAGE_SIZE)
        self.assertEqual(sched.peak_pages, 1)
        # Reclaimed page zero is reused: every segment starts at page zero.
        for seg in sched.segments.values():
            self.assertEqual(seg.start_page, 0)
        # The second-wave objects receive stable, re-derived addresses.
        self.assertEqual(sched.addresses["c"], 0)
        self.assertEqual(sched.addresses["d"], 16)


class InventoryGeometryTests(unittest.TestCase):
    def test_holes_and_tail(self):
        segs = (
            Segment(0, 0, 0, 1, 8, 1),
            Segment(1, 1, 3, 4, 16, 1),
        )
        snap = inspect_free_space(segs, tail_page=4)
        self.assertEqual(snap.holes, ((1, 3),))
        self.assertEqual(snap.total_free_pages, 2)
        self.assertTrue(snap.can_fit(2))
        self.assertFalse(snap.can_fit(3))
        self.assertEqual(snap.largest_hole(), 2)

    def test_empty_inventory(self):
        snap = inspect_free_space((), tail_page=0)
        self.assertEqual(snap.holes, ())
        self.assertEqual(snap.total_free_pages, 0)
        self.assertFalse(snap.can_fit(1))


if __name__ == "__main__":
    unittest.main()
