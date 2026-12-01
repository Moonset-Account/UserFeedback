"""Epoch cutting, reprogram persistence, idle inheritance, input validation."""

from __future__ import annotations

import unittest

from sampling import (
    READ,
    WRITE,
    AccessSample,
    InfeasibleError,
    Mapping,
    ScheduleSegment,
    SlotConfig,
    TargetRegion,
    build_epochs,
    solve,
)
from sampling.epochs import count_context_switches


def _identity_map(start, end, va=0x1000, pa=0x4000, length=0x1000):
    return Mapping(va, pa, length, start, end)


class EpochCuttingTests(unittest.TestCase):
    def test_boundaries_from_schedule_and_mapping(self):
        schedule = [ScheduleSegment(0, 30, tid=1, core=0)]
        # Mapping changes at t=10 while the schedule is unchanged: still an
        # epoch boundary because slot contents (VA->PA) may have to change.
        mappings = [
            _identity_map(0, 10, va=0x1000, pa=0x4000),
            _identity_map(10, 30, va=0x2000, pa=0x4000),
        ]
        epochs = build_epochs(schedule, mappings, [])
        self.assertEqual([(e.start, e.end) for e in epochs], [(0, 10), (10, 30)])
        # Same tid/core: no context switch, but a mapping-driven boundary.
        self.assertEqual(count_context_switches(epochs), 0)

    def test_migration_counts_as_context_switch(self):
        schedule = [
            ScheduleSegment(0, 10, tid=1, core=0),
            ScheduleSegment(10, 20, tid=1, core=1),
        ]
        mappings = [_identity_map(0, 10), _identity_map(10, 20)]
        epochs = build_epochs(schedule, mappings, [])
        self.assertFalse(epochs[0].context_switch_in)
        self.assertTrue(epochs[1].context_switch_in)
        self.assertEqual(count_context_switches(epochs), 1)

    def test_validation_rejects_gap_and_overlap(self):
        good_map = _identity_map(0, 20)
        with self.assertRaises(ValueError):
            build_epochs(
                [ScheduleSegment(0, 10, 1, 0), ScheduleSegment(11, 20, 1, 0)],
                [good_map], [],
            )
        with self.assertRaises(ValueError):
            build_epochs(
                [ScheduleSegment(0, 12, 1, 0), ScheduleSegment(10, 20, 1, 0)],
                [good_map], [],
            )
        with self.assertRaises(ValueError):
            build_epochs(
                [ScheduleSegment(0, 20, 1, 0)],
                [Mapping(0x1000, 0x4000, 0x1000, 0, 20),
                 Mapping(0x1800, 0x5000, 0x1000, 0, 20)], [],
            )
        with self.assertRaises(ValueError):
            build_epochs(
                [ScheduleSegment(0, 20, 1, 0)],
                [_identity_map(0, 10), _identity_map(10, 25)], [],
            )

    def test_sample_wrong_tid_or_unmapped(self):
        schedule = [ScheduleSegment(0, 20, tid=1, core=0)]
        mappings = [_identity_map(0, 20)]
        with self.assertRaises(ValueError):
            build_epochs(schedule, mappings, [AccessSample(1, 2, 0x1000, READ)])
        with self.assertRaises(KeyError):
            epochs = build_epochs(
                schedule, mappings, [AccessSample(1, 1, 0x7777, READ)]
            )
            epochs[0].translate(0x7777)


class ReprogramPersistenceTests(unittest.TestCase):
    def _build(self, second_va):
        # Two epochs on the same core; mapping changes between them.
        schedule = [
            ScheduleSegment(0, 10, tid=1, core=0),
            ScheduleSegment(10, 20, tid=1, core=0),
        ]
        mappings = [
            Mapping(0x1000, 0x4000, 0x1000, 0, 10),
            Mapping(second_va, 0x4000, 0x1000, 10, 20),
        ]
        targets = [TargetRegion(0x4000, 0x100)]
        samples = [
            AccessSample(1, 1, 0x1000, READ),
            AccessSample(11, 1, second_va, READ),
        ]
        return schedule, mappings, targets, samples

    def test_persistent_slot_costs_zero_reprograms(self):
        # Mapping keeps the same VA window: identical slot survives.
        schedule, mappings, targets, samples = self._build(0x1000)
        result = solve(schedule, mappings, targets, samples, slots_per_core=1,
                       max_slot_log2=4)
        self.assertEqual(result.reprograms, 0)
        self.assertEqual(result.initial_writes, 1)
        self.assertEqual(result.total_slot_writes, 1)
        plan = result.core_plans[0]
        self.assertEqual(plan.layouts[0], plan.layouts[1])

    def test_moved_alias_costs_one_reprogram(self):
        # Alias window moves: the slot must be rewritten.
        schedule, mappings, targets, samples = self._build(0x2000)
        result = solve(schedule, mappings, targets, samples, slots_per_core=1,
                       max_slot_log2=4)
        self.assertEqual(result.reprograms, 1)
        self.assertEqual(result.initial_writes, 1)
        self.assertEqual(result.total_slot_writes, 2)
        plan = result.core_plans[0]
        self.assertNotEqual(plan.layouts[0], plan.layouts[1])
        with self.assertRaises(InfeasibleError):
            solve(schedule, mappings, targets, samples, slots_per_core=1,
                  reprogram_budget=0, max_slot_log2=4)

    def test_partial_reprogram_keeps_untouched_slot(self):
        # Two slots: one stays valid across the boundary, one must move.
        schedule = [
            ScheduleSegment(0, 10, tid=1, core=0),
            ScheduleSegment(10, 20, tid=1, core=0),
        ]
        mappings = [
            Mapping(0x1000, 0x4000, 0x1000, 0, 10),
            Mapping(0x1000, 0x4000, 0x1000, 10, 20),
        ]
        targets = [TargetRegion(0x4000, 0x100), TargetRegion(0x4080, 0x10)]
        samples = [
            AccessSample(1, 1, 0x1000, READ),
            AccessSample(2, 1, 0x1080, WRITE),
            AccessSample(11, 1, 0x1000, READ),
            AccessSample(12, 1, 0x1084, WRITE),
        ]
        result = solve(schedule, mappings, targets, samples, slots_per_core=2,
                       max_slot_log2=2)
        plan = result.core_plans[0]
        l0, l1 = plan.layouts[0], plan.layouts[1]
        # The read slot at VA 0x1000 persists; the write slot moves.
        self.assertIn(SlotConfig(0x1000, 1, READ), l0 & l1)
        self.assertEqual(plan.reprograms, 1)

    def test_idle_core_inherits_last_layout_without_writes(self):
        # Core 0 active in epochs 0 and 2, idle in epoch 1.
        schedule = [
            ScheduleSegment(0, 10, tid=1, core=0),
            ScheduleSegment(10, 20, tid=2, core=1),
            ScheduleSegment(20, 30, tid=1, core=0),
        ]
        mappings = [_identity_map(0, 10), _identity_map(10, 20),
                    _identity_map(20, 30)]
        targets = [TargetRegion(0x4000, 0x100)]
        samples = [
            AccessSample(1, 1, 0x1000, READ),
            AccessSample(11, 2, 0x1004, WRITE),
            AccessSample(21, 1, 0x1000, READ),
        ]
        result = solve(schedule, mappings, targets, samples, slots_per_core=1,
                       max_slot_log2=2)
        plan0 = next(p for p in result.core_plans if p.core == 0)
        # Idle epoch inherits the programmed layout and needs no rewrite.
        self.assertEqual(plan0.layouts[0], plan0.layouts[1])
        self.assertEqual(plan0.layouts[1], plan0.layouts[2])
        self.assertEqual(plan0.reprograms, 0)
        # The idle-epoch sample belongs to core 1 and cannot match core 0.
        attr = next(a for a in result.attributions if a.sample.time == 11)
        self.assertEqual(attr.core, 1)
        plan1 = next(p for p in result.core_plans if p.core == 1)
        self.assertTrue(attr.interrupt)
        self.assertEqual(plan1.initial_writes, 1)


class NoSampleTests(unittest.TestCase):
    def test_empty_trace_layouts_are_empty(self):
        schedule = [ScheduleSegment(0, 10, tid=1, core=0)]
        mappings = [_identity_map(0, 10)]
        result = solve(schedule, mappings, [TargetRegion(0x4000, 0x10)], [],
                       slots_per_core=2)
        self.assertEqual(result.target_sample_count, 0)
        self.assertEqual(result.interrupt_count, 0)
        self.assertEqual(result.reprograms, 0)
        self.assertEqual(result.core_plans[0].layouts[0], frozenset())


if __name__ == "__main__":
    unittest.main()
