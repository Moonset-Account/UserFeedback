"""Brute-force cross-check on small synthetic traces.

An independent enumeration (no DP, no Pareto pruning) walks every feasible
layout path and computes the same three objectives.  Random but seeded small
traces cover interleaved schedule/mapping boundaries, two cores, aliases and
mixed R/W samples.  The exact solver must match the brute-force optimum, both
without and with a reprogram budget.
"""

from __future__ import annotations

import random
import unittest
from itertools import combinations, product

from sampling import (
    READ,
    WRITE,
    AccessSample,
    InfeasibleError,
    Mapping,
    ScheduleSegment,
    TargetRegion,
    solve,
)
from sampling.epochs import build_epochs
from sampling.model import SlotConfig


def _all_aligned_slots(vaddr, kind, max_log2):
    out = []
    size = 1
    while size <= (1 << max_log2):
        out.append(SlotConfig((vaddr // size) * size, size, kind))
        size <<= 1
    return out


def brute_force(epochs, targets, slots_per_core, max_log2, budget):
    """Independent exhaustive optimizer; returns (irrelevant, reprograms) or None."""
    cores = sorted({e.core for e in epochs})
    per_core_choices = {}

    for core in cores:
        active = [e for e in epochs if e.core == core]
        per_epoch_layouts = []
        for epoch in active:
            flags = []
            for s in epoch.samples:
                pa = epoch.translate(s.vaddr)
                flags.append(any(r.contains(pa) for r in targets))
            target_total = sum(flags)

            candidates = set()
            for s, flag in zip(epoch.samples, flags):
                if flag:
                    candidates.update(_all_aligned_slots(s.vaddr, s.kind, max_log2))
            candidates = list(candidates)

            feasible = []
            for r in range(0, min(slots_per_core, len(candidates)) + 1):
                for combo in combinations(candidates, r):
                    layout = frozenset(combo)
                    covered = 0
                    irrelevant = 0
                    interrupts = 0
                    for s, flag in zip(epoch.samples, flags):
                        hit = any(sl.matches(s.vaddr, s.kind) for sl in layout)
                        if hit:
                            interrupts += 1
                            if flag:
                                covered += 1
                            else:
                                irrelevant += 1
                    if covered == target_total:
                        feasible.append((layout, interrupts, irrelevant))
            if not feasible:
                return None
            per_epoch_layouts.append(feasible)

        paths = []
        for path in product(*per_epoch_layouts):
            reprograms = 0
            initial = len(path[0][0])
            irrelevant = sum(p[2] for p in path)
            interrupts = sum(p[1] for p in path)
            for prev, cur in zip(path, path[1:]):
                reprograms += len(cur[0] - prev[0])
            paths.append((irrelevant, reprograms, initial, interrupts,
                          tuple(p[0] for p in path)))
        per_core_choices[core] = paths

    best = None
    for combo in product(*(per_core_choices[c] for c in cores)):
        irr = sum(p[0] for p in combo)
        rep = sum(p[1] for p in combo)
        if budget is not None and rep > budget:
            continue
        init = sum(p[2] for p in combo)
        intr = sum(p[3] for p in combo)
        key = (irr, rep, init, intr)
        if best is None or key < best:
            best = key
    return best


def make_trace(rng):
    """Build a feasible-ish small trace over 3 epochs and up to 2 cores."""
    cores = [rng.randrange(2), rng.randrange(2), rng.randrange(2)]
    schedule = [
        ScheduleSegment(0, 10, tid=1, core=cores[0]),
        ScheduleSegment(10, 20, tid=1, core=cores[1]),
        ScheduleSegment(20, 30, tid=1, core=cores[2]),
    ]

    # Distinct VA windows per epoch may alias the same target physical page.
    va_windows = [0x1000, 0x2000, 0x3000]
    mappings = []
    for epoch_idx, window in enumerate(va_windows):
        start, end = epoch_idx * 10, epoch_idx * 10 + 10
        mappings.append(Mapping(window, 0x4000, 0x100, start, end))

    targets = [TargetRegion(0x4000, 0x40)]
    samples = []
    for epoch_idx, window in enumerate(va_windows):
        t0 = epoch_idx * 10
        for j in range(rng.randrange(1, 4)):
            kind = rng.choice([READ, WRITE])
            va = window + rng.choice([0, 4, 8, 0x10, 0x80, 0xC0])
            samples.append(AccessSample(t0 + 1 + j, 1, va, kind))
        # Occasionally a non-target access to exercise irrelevant interrupts.
        if rng.random() < 0.5:
            va = window + rng.choice([0x20, 0x30, 0x60])
            samples.append(AccessSample(t0 + 5, 1, va, READ))
    samples.sort(key=lambda s: s.time)
    return schedule, mappings, targets, samples


class BruteForceCrossCheck(unittest.TestCase):
    def test_matches_exhaustive_optimum(self):
        rng = random.Random(20261202)
        checked = 0
        attempts = 0
        while checked < 12 and attempts < 60:
            attempts += 1
            schedule, mappings, targets, samples = make_trace(rng)
            try:
                epochs = build_epochs(schedule, mappings, samples)
            except ValueError:
                continue
            try:
                result = solve(
                    schedule, mappings, targets, samples,
                    slots_per_core=2, max_slot_log2=2,
                )
            except InfeasibleError:
                # Brute force must agree that no feasible path exists.
                self.assertIsNone(
                    brute_force(epochs, targets, 2, 2, None)
                )
                continue

            expected = brute_force(epochs, targets, 2, 2, None)
            self.assertIsNotNone(expected)
            self.assertEqual(result.irrelevant_interrupt_count, expected[0])
            self.assertEqual(result.reprograms, expected[1])
            self.assertEqual(result.initial_writes, expected[2])
            self.assertEqual(result.interrupt_count, expected[3])
            result.assert_full_coverage()

            # Budgeted variant: pick a budget around the optimum.
            budget = max(0, expected[1] - rng.choice([0, 1, 2]))
            bf_budgeted = brute_force(epochs, targets, 2, 2, budget)
            if bf_budgeted is None:
                with self.assertRaises(InfeasibleError):
                    solve(
                        schedule, mappings, targets, samples,
                        slots_per_core=2, max_slot_log2=2,
                        reprogram_budget=budget,
                    )
            else:
                budgeted = solve(
                    schedule, mappings, targets, samples,
                    slots_per_core=2, max_slot_log2=2,
                    reprogram_budget=budget,
                )
                self.assertEqual(
                    budgeted.irrelevant_interrupt_count, bf_budgeted[0]
                )
                self.assertEqual(budgeted.reprograms, bf_budgeted[1])
                self.assertLessEqual(budgeted.reprograms, budget)
            checked += 1

        self.assertGreaterEqual(checked, 12)


if __name__ == "__main__":
    unittest.main()
