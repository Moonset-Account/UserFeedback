"""The required fragmentation cross-check.

Two instants are constructed with the *same* number of total free pages but
different free-hole layouts.  A segment can only occupy one contiguous hole,
so the scattered moment cannot host the next 2-page run while the compacted
moment can -- despite the identical free-page count.
"""

import _bootstrap  # noqa: F401  (sys.path setup, must precede package imports)

import unittest

from slab_alloc.engine import (
    FreeSpaceInventory,
    inspect_free_space,
    replay_and_verify,
    simulate,
)
from slab_alloc.model import Segment, SizeClass, alloc, free

from scenarios import (
    FRAGMENT_CLASSES,
    PAGE_SIZE,
    TRACE_FRAGMENT,
    classes,
)


def _scattered_inventory() -> FreeSpaceInventory:
    # Three occupied single pages at pages 1, 3 and 5, inside a 6-page arena:
    # free = {[0,1), [2,3), [4,5), [5,6)} -> three usable 1-page holes
    # ([4,5) and [5,6) stay distinct while page 5 is owned), 3 free pages.
    inv = FreeSpaceInventory(page_size=PAGE_SIZE)
    inv.add_segment(Segment(0, 0, 1, 2, 8, 1))
    inv.add_segment(Segment(1, 1, 3, 4, 16, 1))
    inv.add_segment(Segment(2, 2, 5, 6, 96, 1))
    inv.tail_page = 6
    return inv


def _compacted_inventory() -> FreeSpaceInventory:
    # Same owned page count (3 pages) but packed at the low end, inside the
    # same 6-page arena: free = {[3,6)} -> 3 free pages in one contiguous run.
    inv = FreeSpaceInventory(page_size=PAGE_SIZE)
    inv.add_segment(Segment(0, 0, 0, 1, 8, 1))
    inv.add_segment(Segment(1, 1, 1, 2, 16, 1))
    inv.add_segment(Segment(2, 2, 2, 3, 96, 1))
    inv.tail_page = 6
    return inv


class SameFreePagesDifferentFitTests(unittest.TestCase):
    def test_identical_free_page_counts_different_fit(self):
        scattered = _scattered_inventory().snapshot()
        compacted = _compacted_inventory().snapshot()

        # The premise: identical total free pages and identical tail.
        self.assertEqual(scattered.total_free_pages,
                         compacted.total_free_pages, 3)
        self.assertEqual(scattered.tail_page, compacted.tail_page, 6)

        # A 2-page run fits only the compacted layout.
        self.assertFalse(scattered.can_fit(2),
                         "scattered 1-page holes must reject a 2-page run")
        self.assertTrue(compacted.can_fit(2),
                        "compacted 3-page hole must accept a 2-page run")
        # A 1-page run fits both.
        self.assertTrue(scattered.can_fit(1))
        self.assertTrue(compacted.can_fit(1))

    def test_inventory_removal_merges_holes(self):
        inv = _scattered_inventory()
        inv.remove_segment(2)  # free page 5 -> merges [4,5) and [5,6)
        snap = inv.snapshot()
        self.assertEqual(snap.holes, ((0, 1), (2, 3), (4, 6)))
        self.assertEqual(snap.total_free_pages, 4)
        self.assertTrue(snap.can_fit(2))
        inv.remove_segment(1)  # free page 3 -> merges [2,3) with [4,6)? no:
        # page 3 adjacent to [4,6), forming [2,6)
        snap = inv.snapshot()
        self.assertEqual(snap.holes, ((0, 1), (2, 6)))
        self.assertTrue(snap.can_fit(4))
        inv.remove_segment(0)
        snap = inv.snapshot()
        # Arena end is remembered; the whole span is one free hole.
        self.assertEqual(snap.holes, ((0, 6),))
        self.assertEqual(snap.total_free_pages, 6)

    def test_inventory_rejects_overlapping_segments(self):
        inv = FreeSpaceInventory(page_size=PAGE_SIZE)
        inv.add_segment(Segment(0, 0, 0, 2, 8, 2))
        with self.assertRaises(ValueError):
            inv.add_segment(Segment(1, 1, 1, 3, 16, 2))

    def test_end_to_end_fragmentation_peak(self):
        cls = classes(FRAGMENT_CLASSES)
        sched = simulate(TRACE_FRAGMENT, cls, PAGE_SIZE)
        replay_and_verify(TRACE_FRAGMENT, sched, cls, PAGE_SIZE)

        # The second 33-byte object cannot use the scattered 1-page holes and
        # needs a fresh 2-page run, pushing the tail to page 5.
        self.assertEqual(sched.peak_pages, 5)
        c1_seg = sched.segments[sched.segment_by_alloc["c1"][0]]
        c2_seg = sched.segments[sched.segment_by_alloc["c2"][0]]
        self.assertEqual((c1_seg.start_page, c1_seg.end_page), (1, 3))
        self.assertEqual((c2_seg.start_page, c2_seg.end_page), (3, 5))

        # At the instant just before c2 both A segments have been returned
        # (events 17 and 18); only the C run [1,3) remains live, so the pages
        # [0,1) and [3,4) are two separate 1-page holes.
        c2_event = next(i for i, e in enumerate(TRACE_FRAGMENT)
                        if getattr(e, "object_id", None) == "c2")
        returned_before = {s for ev, s in sched.returns if ev < c2_event}
        before = {sid: seg for sid, seg in sched.segments.items()
                  if sid not in returned_before and sid != c2_seg.seg_id}
        self.assertEqual(
            sorted((seg.start_page, seg.end_page) for seg in before.values()),
            [(1, 3)],
        )
        snap = inspect_free_space(tuple(before.values()), tail_page=4)
        self.assertEqual(snap.holes, ((0, 1), (3, 4)))
        self.assertEqual(snap.total_free_pages, 2)
        self.assertFalse(snap.can_fit(2))

        # The ninth small object could not reuse the full first A segment and
        # had to create a second one, producing the scattered layout.
        a1_seg = sched.segment_by_alloc["p0"][0]
        a2_seg = sched.segment_by_alloc["a2"][0]
        self.assertNotEqual(a1_seg, a2_seg)
        self.assertEqual(
            (sched.segments[a1_seg].start_page,
             sched.segments[a1_seg].end_page),
            (0, 1),
        )
        self.assertEqual(
            (sched.segments[a2_seg].start_page,
             sched.segments[a2_seg].end_page),
            (3, 4),
        )


if __name__ == "__main__":
    unittest.main()
