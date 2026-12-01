"""Hand-computed short trace: aliased mappings and cross-core migration coexist.

Timeline (integer time units):

    schedule
      [ 0, 10): tid 1 on core 0
      [10, 20): tid 1 on core 1     (migration -> context switch)
      [20, 30): tid 1 on core 0     (migration back -> context switch)

    mapping table A, valid [0, 20)
      VA [0x1000, 0x1800) -> PA [0x4000, 0x4800)
      VA [0x1800, 0x1a00) -> PA [0x6000, 0x6200)
      VA [0x8000, 0x9000) -> PA [0x5000, 0x6000)

    mapping table B, valid [20, 30)
      VA [0x2000, 0x2800) -> PA [0x4000, 0x4800)  (alias of the target page)
      VA [0x2800, 0x2a00) -> PA [0x6000, 0x6200)  (alias)
      VA [0x8000, 0x9000) -> PA [0x5000, 0x6000)

    target physical regions
      PA [0x4000, 0x4800) and PA [0x6000, 0x6080)

Samples (9): 7 target, 2 non-target.  Hardware: 2 slots per core.

Hand-computed optimum
---------------------
Epoch 1 (core 1) must cover R@0x1008 (PA 0x4008), R@0x1808 (PA 0x6008) and
W@0x1020 (PA 0x4020) with only 2 slots.  The two reads straddle the 0x1800
mapping boundary: every naturally aligned power-of-two block containing both
addresses is at least 0x1000 bytes (base 0x1000), which also covers the
non-target R@0x1908 (PA 0x6108).  Hence at least one irrelevant interrupt is
unavoidable.  Epoch 0 and epoch 2 use two size-1 slots each; the alias move
from VA 0x1000 to VA 0x2000 means no slot configuration survives, so core 0
pays exactly 2 reprograms at the [20, 30) boundary.

    irrelevant interrupts : 1   (proved minimal above)
    reprograms            : 2   (proved minimal: both slots must move)
    initial slot writes   : 4
    total slot writes     : 6
    interrupts            : 8   (s2 at VA 0x8000 matches nothing)
    context switches      : 2
"""

from __future__ import annotations

import unittest

from sampling import (
    READ,
    AccessSample,
    InfeasibleError,
    Mapping,
    ScheduleSegment,
    SlotConfig,
    TargetRegion,
    solve,
)

PAGE = 0x1000


def build_trace():
    schedule = [
        ScheduleSegment(0, 10, tid=1, core=0),
        ScheduleSegment(10, 20, tid=1, core=1),
        ScheduleSegment(20, 30, tid=1, core=0),
    ]
    mappings = [
        Mapping(0x1000, 0x4000, 0x800, 0, 20),
        Mapping(0x1800, 0x6000, 0x200, 0, 20),
        Mapping(0x8000, 0x5000, PAGE, 0, 20),
        Mapping(0x2000, 0x4000, 0x800, 20, 30),
        Mapping(0x2800, 0x6000, 0x200, 20, 30),
        Mapping(0x8000, 0x5000, PAGE, 20, 30),
    ]
    targets = [TargetRegion(0x4000, 0x800), TargetRegion(0x6000, 0x80)]
    samples = [
        AccessSample(1, 1, 0x1000, READ),    # s0 target
        AccessSample(2, 1, 0x1004, "W"),    # s1 target
        AccessSample(3, 1, 0x8000, READ),   # s2 non-target, never covered
        AccessSample(11, 1, 0x1008, READ),  # s3 target
        AccessSample(12, 1, 0x1808, READ),  # s4 target (second region)
        AccessSample(13, 1, 0x1020, "W"),   # s5 target
        AccessSample(14, 1, 0x1908, READ),  # s6 non-target, forces trade-off
        AccessSample(21, 1, 0x2000, READ),  # s7 target via alias VA
        AccessSample(22, 1, 0x2004, "W"),   # s8 target via alias VA
    ]
    return schedule, mappings, targets, samples


class HandTraceTests(unittest.TestCase):
    def test_hand_computed_optimum(self):
        schedule, mappings, targets, samples = build_trace()
        result = solve(
            schedule, mappings, targets, samples,
            slots_per_core=2, reprogram_budget=None, max_slot_log2=12,
        )

        result.assert_full_coverage()
        self.assertEqual(result.target_sample_count, 7)
        self.assertEqual(result.covered_target_sample_count, 7)
        self.assertEqual(result.irrelevant_interrupt_count, 1)
        self.assertEqual(result.reprograms, 2)
        self.assertEqual(result.initial_writes, 4)
        self.assertEqual(result.total_slot_writes, 6)
        self.assertEqual(result.interrupt_count, 8)
        self.assertEqual(result.context_switches, 2)
        self.assertEqual(len(result.epochs), 3)

    def test_aliased_accesses_need_distinct_slots_and_share_physical_byte(self):
        schedule, mappings, targets, samples = build_trace()
        result = solve(
            schedule, mappings, targets, samples,
            slots_per_core=2, max_slot_log2=12,
        )
        by_time = {a.sample.time: a for a in result.attributions}
        # s0 and s7 hit the same physical byte through different virtual aliases.
        self.assertEqual(by_time[1].paddr, 0x4000)
        self.assertEqual(by_time[21].paddr, 0x4000)
        self.assertEqual(by_time[1].matched_slots[0].base, 0x1000)
        self.assertEqual(by_time[21].matched_slots[0].base, 0x2000)
        self.assertNotEqual(
            by_time[1].matched_slots, by_time[21].matched_slots
        )

    def test_forced_irrelevant_interrupt_attribution(self):
        schedule, mappings, targets, samples = build_trace()
        result = solve(
            schedule, mappings, targets, samples,
            slots_per_core=2, max_slot_log2=12,
        )
        by_time = {a.sample.time: a for a in result.attributions}
        s6 = by_time[14]
        self.assertFalse(s6.is_target)
        self.assertTrue(s6.interrupt)
        self.assertEqual(len(s6.matched_slots), 1)
        big = s6.matched_slots[0]
        # The straddling read slot must be at least one page and aligned.
        self.assertEqual(big.kind, READ)
        self.assertGreaterEqual(big.size, PAGE)
        self.assertEqual(big.base % big.size, 0)
        # The same slot covers the two straddling target reads.
        self.assertIn(big, by_time[11].matched_slots)
        self.assertIn(big, by_time[12].matched_slots)
        # s2 never raises an interrupt.
        self.assertFalse(by_time[3].interrupt)
        self.assertEqual(by_time[3].matched_slots, ())

    def test_budget_feasible_at_two_infeasible_at_one(self):
        schedule, mappings, targets, samples = build_trace()
        ok = solve(
            schedule, mappings, targets, samples,
            slots_per_core=2, reprogram_budget=2, max_slot_log2=12,
        )
        self.assertEqual(ok.reprograms, 2)
        with self.assertRaises(InfeasibleError):
            solve(
                schedule, mappings, targets, samples,
                slots_per_core=2, reprogram_budget=1, max_slot_log2=12,
            )

    def test_single_slot_is_infeasible_for_mixed_kind_epoch(self):
        schedule, mappings, targets, samples = build_trace()
        with self.assertRaises(InfeasibleError):
            solve(
                schedule, mappings, targets, samples,
                slots_per_core=1, max_slot_log2=12,
            )

    def test_extra_slot_removes_the_forced_irrelevant_interrupt(self):
        # The irrelevant interrupt is caused by slot pressure: with three
        # size-1 slots every target gets its own slot and no non-target
        # access is ever matched.
        schedule, mappings, targets, samples = build_trace()
        result = solve(
            schedule, mappings, targets, samples,
            slots_per_core=3, max_slot_log2=0,
        )
        result.assert_full_coverage()
        self.assertEqual(result.irrelevant_interrupt_count, 0)
        self.assertEqual(result.interrupt_count, 7)
        self.assertTrue(all(s.size == 1 for p in result.core_plans
                            for layout in p.layouts for s in layout))

    def test_size_one_only_with_two_slots_is_infeasible(self):
        schedule, mappings, targets, samples = build_trace()
        with self.assertRaises(InfeasibleError):
            solve(
                schedule, mappings, targets, samples,
                slots_per_core=2, max_slot_log2=0,
            )

    def test_layouts_reported_per_epoch_and_core(self):
        schedule, mappings, targets, samples = build_trace()
        result = solve(
            schedule, mappings, targets, samples,
            slots_per_core=2, max_slot_log2=12,
        )
        plans = {p.core: p for p in result.core_plans}
        self.assertEqual(set(plans), {0, 1})
        self.assertEqual(plans[0].initial_writes, 2)
        self.assertEqual(plans[1].initial_writes, 2)
        # Core 0's epoch-2 layout moved entirely onto the alias virtual page.
        epoch2_layout = plans[0].layouts[2]
        self.assertEqual(len(epoch2_layout), 2)
        kinds = {s.kind for s in epoch2_layout}
        self.assertEqual(kinds, {READ, "W"})
        for slot in epoch2_layout:
            self.assertEqual(slot.base % slot.size, 0)
            # Every slot lives in the alias window [0x2000, 0x2800).
            self.assertTrue(0x2000 <= slot.base < 0x2800)
        # Replay: both alias target samples are covered on core 0.
        e2 = next(a for a in result.attributions if a.sample.time == 21)
        e3 = next(a for a in result.attributions if a.sample.time == 22)
        self.assertTrue(e2.interrupt and e3.interrupt)
        self.assertEqual(e2.core, 0)
        self.assertEqual(e3.core, 0)
        # Core 1 is idle outside epoch 1: nothing programmed before its
        # active epoch; afterwards the layout is inherited (no rewrite, and
        # no sample runs on core 1 so the inherited slots cannot fire).
        self.assertEqual(plans[1].layouts[0], frozenset())
        self.assertEqual(plans[1].layouts[2], plans[1].layouts[1])
        self.assertEqual(plans[1].reprograms, 0)
        epoch1_layout = plans[1].layouts[1]
        self.assertEqual(len(epoch1_layout), 2)
        self.assertTrue(all(isinstance(s, SlotConfig) for s in epoch1_layout))


if __name__ == "__main__":
    unittest.main()
