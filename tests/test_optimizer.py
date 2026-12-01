"""Optimizer tests: one shared table across traces, ranking and tie-breaks."""

import _bootstrap  # noqa: F401  (sys.path setup, must precede package imports)

import unittest

from slab_alloc.engine import InfeasibleTrace, replay_and_verify
from slab_alloc.model import SizeClass, alloc, free
from slab_alloc.optimizer import MAX_SIZE_CLASSES, optimize_size_table

from scenarios import (
    CANDIDATES,
    PAGE_SIZE,
    TRACE_SET_X,
    TRACE_SET_Y,
    TRACE_WASTE,
    classes,
)


class OptimizerTests(unittest.TestCase):
    def test_single_shared_table_serves_all_traces(self):
        traces = {"X": TRACE_SET_X, "Y": TRACE_SET_Y}
        result = optimize_size_table(
            traces, classes(CANDIDATES), page_size=PAGE_SIZE
        )
        self.assertLessEqual(len(result.classes), MAX_SIZE_CLASSES)
        slot_sizes = [sc.slot_size for sc in result.classes]
        # Both traces contain 16-byte objects, so a >=16 class must exist;
        # 8-byte objects must also be coverable.
        self.assertIn(16, slot_sizes)
        self.assertTrue(any(s >= 8 for s in slot_sizes))

        for name, trace in traces.items():
            sched = result.schedules[name]
            replay_and_verify(trace, sched, result.classes, PAGE_SIZE)
            self.assertLessEqual(sched.peak_pages, result.worst_peak_pages)

        # The same tuple object is reused per trace -- no per-trace switching.
        for sched in result.schedules.values():
            for sid, seg in sched.segments.items():
                sc = result.classes[seg.class_index]
                self.assertEqual(seg.slot_size, sc.slot_size)
                self.assertEqual(seg.run_pages, sc.run_pages)

    def test_worst_peak_is_the_maximum_over_traces(self):
        traces = {"X": TRACE_SET_X, "Y": TRACE_SET_Y}
        result = optimize_size_table(
            traces, classes(CANDIDATES), page_size=PAGE_SIZE
        )
        self.assertEqual(
            result.worst_peak_pages,
            max(s.peak_pages for s in result.schedules.values()),
        )

    def test_table_wider_than_four_classes_rejected(self):
        with self.assertRaises(ValueError):
            optimize_size_table(
                {"X": TRACE_SET_X},
                classes(CANDIDATES),
                page_size=PAGE_SIZE,
                max_classes=5,
            )

    def test_no_feasible_table_raises(self):
        # Only an 8-byte class exists but the trace needs 16 bytes.
        with self.assertRaises(InfeasibleTrace):
            optimize_size_table(
                {"X": [alloc("big", 16)]},
                classes([(8, 1)]),
                page_size=PAGE_SIZE,
            )

    def test_duplicate_candidate_slot_sizes_rejected(self):
        with self.assertRaises(ValueError):
            optimize_size_table(
                {"X": TRACE_WASTE},
                (SizeClass(8, 1), SizeClass(8, 2)),
                page_size=PAGE_SIZE,
            )

    def test_tie_break_prefers_less_in_slot_waste(self):
        # Two tables achieve the same 1-page peak for two 6-byte objects:
        # the 8-byte class wastes 2 B/object, the 16-byte class wastes 10.
        result = optimize_size_table(
            {"W": TRACE_WASTE},
            classes([(8, 1), (16, 1)]),
            page_size=PAGE_SIZE,
        )
        self.assertEqual([sc.slot_size for sc in result.classes], [8])
        self.assertEqual(result.total_slot_waste, 4)
        replay_and_verify(TRACE_WASTE, result.schedules["W"],
                          result.classes, PAGE_SIZE)

    def test_smaller_table_preferred_only_via_objective_and_waste(self):
        # A trace of 8-byte objects: the single 8-byte class wins on waste.
        trace = [alloc("a", 8), alloc("b", 8), free("a"), free("b")]
        result = optimize_size_table(
            {"T": trace},
            classes([(8, 1), (16, 1), (32, 2)]),
            page_size=PAGE_SIZE,
        )
        self.assertEqual(len(result.classes), 1)
        self.assertEqual(result.classes[0].slot_size, 8)

    def test_run_length_controls_segment_capacity(self):
        # 12 simultaneously live 8-byte objects.
        # A 1-page run holds 8 slots -> two segments -> peak 2 pages.
        # A 2-page run of a wider 16-byte class holds 8 slots as well, so the
        # optimizer must compare both candidate tables on peak then waste.
        trace = [alloc(f"o{i}", 8) for i in range(12)]
        result = optimize_size_table(
            {"T": trace},
            (SizeClass(8, 1), SizeClass(16, 2)),
            page_size=PAGE_SIZE,
        )
        self.assertEqual(result.worst_peak_pages, 2)
        self.assertEqual(result.classes[0].slot_size, 8)
        replay_and_verify(trace, result.schedules["T"], result.classes,
                          PAGE_SIZE)

    def test_large_run_class_can_hold_all_twelve_in_one_segment(self):
        # 16-byte slots on a 3-page run = 192 bytes -> 12 slots exactly, so a
        # single segment covers all twelve live objects at a 3-page peak; the
        # 1-page 8-byte table needs two segments (2-page peak) and wins.
        trace = [alloc(f"o{i}", 8) for i in range(12)]
        result = optimize_size_table(
            {"T": trace},
            (SizeClass(8, 1), SizeClass(16, 3)),
            page_size=PAGE_SIZE,
        )
        self.assertEqual(result.worst_peak_pages, 2)
        # But the 3-page table, evaluated alone, does fit all twelve objects.
        big = classes([(16, 3)])
        from slab_alloc.engine import simulate
        sched = simulate(trace, big, PAGE_SIZE)
        self.assertEqual(sched.peak_pages, 3)
        self.assertEqual(len(sched.segments), 1)
        replay_and_verify(trace, sched, big, PAGE_SIZE)

    def test_report_contains_addresses_and_return_events(self):
        result = optimize_size_table(
            {"X": TRACE_SET_X}, classes(CANDIDATES), page_size=PAGE_SIZE
        )
        report = result.format_report()
        self.assertIn("address", report)
        self.assertIn("return segment", report)
        self.assertIn("Worst-case peak", report)


if __name__ == "__main__":
    unittest.main()
