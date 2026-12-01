"""Slot mechanics: natural alignment, power-of-two, kind match, multi-hit."""

from __future__ import annotations

import unittest

from sampling import (
    READ,
    WRITE,
    AccessSample,
    Mapping,
    ScheduleSegment,
    SlotConfig,
    TargetRegion,
    candidate_slots,
    evaluate_layout,
    solve,
)


def _one_epoch_trace(samples):
    schedule = [ScheduleSegment(0, 10, tid=1, core=0)]
    mappings = [Mapping(0x1000, 0x4000, 0x1000, 0, 10)]
    targets = [TargetRegion(0x4000, 0x1000)]
    return schedule, mappings, targets, samples


class SlotRuleTests(unittest.TestCase):
    def test_slot_requires_power_of_two(self):
        SlotConfig(0, 1, READ)
        SlotConfig(0, 1024, WRITE)
        for bad in (0, 3, 6, 12):
            with self.assertRaises(ValueError):
                SlotConfig(0, bad, READ)

    def test_slot_requires_natural_alignment(self):
        SlotConfig(0x200, 0x100, READ)
        SlotConfig(0x200, 0x200, WRITE)
        with self.assertRaises(ValueError):
            SlotConfig(0x10, 0x100, READ)
        with self.assertRaises(ValueError):
            SlotConfig(0x180, 0x100, WRITE)
        with self.assertRaises(ValueError):
            SlotConfig(-1, 1, READ)

    def test_slot_matches_kind_and_range(self):
        s = SlotConfig(0x100, 0x10, READ)
        self.assertTrue(s.matches(0x100, READ))
        self.assertTrue(s.matches(0x10F, READ))
        self.assertFalse(s.matches(0x110, READ))
        self.assertFalse(s.matches(0x100, WRITE))
        w = SlotConfig(0x100, 0x10, WRITE)
        self.assertTrue(w.matches(0x105, WRITE))
        self.assertFalse(w.matches(0x105, READ))

    def test_multiple_slots_one_access_single_interrupt(self):
        # The dedup rule is a replay property: build a layout with several
        # nested matching slots and evaluate it directly.  The solver itself
        # never emits redundant extra slots because they cannot lower any
        # objective.
        from sampling.epochs import build_epochs

        samples = [AccessSample(1, 1, 0x1010, READ)]
        schedule, mappings, targets, _ = _one_epoch_trace(samples)
        epoch = build_epochs(schedule, mappings, samples)[0]
        layout = frozenset({
            SlotConfig(0x1010, 1, READ),
            SlotConfig(0x1010, 2, READ),
            SlotConfig(0x1010, 4, READ),
            SlotConfig(0x1000, 0x20, READ),
        })
        interrupts, irrelevant, covered = evaluate_layout(
            layout, epoch, [True]
        )
        self.assertEqual(interrupts, 1)
        self.assertEqual(covered, 1)
        self.assertEqual(irrelevant, 0)

        # The end-to-end solver still reports exactly one interrupt and
        # chooses the single smallest covering slot.
        result = solve(
            schedule, mappings, targets, samples,
            slots_per_core=4, max_slot_log2=4,
        )
        attr = result.attributions[0]
        self.assertTrue(attr.interrupt)
        self.assertEqual(len(attr.matched_slots), 1)
        self.assertEqual(result.interrupt_count, 1)

    def test_irrelevant_match_still_interrupts_software_filters(self):
        # Two target reads sit far apart; with one slot the only covering
        # choice is a coarse block that also catches a non-target access.
        schedule = [ScheduleSegment(0, 10, tid=1, core=0)]
        mappings = [Mapping(0x1000, 0x4000, 0x1000, 0, 10)]
        targets = [TargetRegion(0x4100, 0x10), TargetRegion(0x4200, 0x10)]
        samples = [
            AccessSample(1, 1, 0x1100, READ),  # target
            AccessSample(2, 1, 0x1200, READ),  # target
            AccessSample(3, 1, 0x1010, READ),  # non-target, unavoidable hit
        ]
        result = solve(
            schedule, mappings, targets, samples,
            slots_per_core=1, max_slot_log2=12,
        )
        by_time = {a.sample.time: a for a in result.attributions}
        self.assertTrue(by_time[1].is_target and by_time[1].interrupt)
        self.assertFalse(by_time[3].is_target)
        self.assertTrue(by_time[3].interrupt)
        # Hardware raised three interrupts; software would discard one.
        self.assertEqual(result.interrupt_count, 3)
        self.assertEqual(result.irrelevant_interrupt_count, 1)
        result.assert_full_coverage()

    def test_candidate_slots_only_cover_target_accesses(self):
        schedule, mappings, targets, samples = _one_epoch_trace([
            AccessSample(1, 1, 0x1001, READ),
            AccessSample(2, 1, 0x1002, WRITE),
        ])
        from sampling.epochs import build_epochs

        epoch = build_epochs(schedule, mappings, samples)[0]
        va_target = {(s.vaddr, s.kind): True for s in epoch.samples}
        slots = candidate_slots(epoch, va_target, max_slot_log2=3)
        for slot in slots:
            self.assertTrue(
                any(slot.matches(va, kind) for (va, kind) in va_target)
            )
        # Max size respected: 1 << 3 = 8.
        self.assertEqual(max(s.size for s in slots), 8)
        self.assertEqual({s.kind for s in slots}, {READ, WRITE})

    def test_evaluate_layout_counts(self):
        schedule, mappings, targets, samples = _one_epoch_trace([
            AccessSample(1, 1, 0x1000, READ),
            AccessSample(2, 1, 0x1000, WRITE),
            AccessSample(3, 1, 0x1008, READ),
        ])
        from sampling.epochs import build_epochs

        epoch = build_epochs(schedule, mappings, samples)[0]
        flags = [True, True, False]
        layout = frozenset({
            SlotConfig(0x1000, 0x10, READ),
            SlotConfig(0x1000, 1, WRITE),
        })
        interrupts, irrelevant, covered = evaluate_layout(layout, epoch, flags)
        self.assertEqual((interrupts, irrelevant, covered), (3, 1, 2))


if __name__ == "__main__":
    unittest.main()
