"""Optimality evidence: the exact planner vs an independent brute-force oracle.

The oracle in this file is written with plain ``itertools`` enumeration and
does not share the planner's search/branch-and-bound code (it only reuses the
low-level codec predicates).  For each tiny random spec it enumerates every
base assignment, every aligned object placement and every trampoline packing
and records the minimum total trampoline bytes.  The planner's answer must
match exactly, and its rebuilt bytes must verify.
"""

import itertools
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from heap_planner import (
    NoFeasibleLayout,
    plan_heap,
    random_tight_spec,
    scenario,
    verify_relocation,
)
from heap_planner.codec import (
    aligned_starts,
    intervals_overlap,
    is_narrow_reachable,
)
from heap_planner.model import validate_spec


def brute_force_min_bytes(spec):
    """Independent exhaustive oracle.

    Returns the minimum trampoline byte total, or ``None`` when no feasible
    layout exists under the documented model.
    """
    validate_spec(spec)
    object_map = {o.id: o for o in spec.objects}
    base_map = {b.id: b for b in spec.bases}
    base_ids = [b.id for b in spec.bases]

    emitters: list[str] = []
    for r in spec.refs:
        if r.source not in emitters:
            emitters.append(r.source)

    fixed_intervals = [
        (o.fixed_address, o.fixed_address + o.size)
        for o in spec.objects
        if o.fixed_address is not None
    ]

    movable = [o for o in spec.objects if o.fixed_address is None]
    domains: dict[str, list[int]] = {}
    for o in movable:
        domains[o.id] = [
            a
            for a in aligned_starts(
                spec.heap_start, spec.heap_end, o.alignment, o.size
            )
            if not any(
                intervals_overlap(a, a + o.size, fs, fe)
                for fs, fe in fixed_intervals
            )
        ]

    pol = spec.trampoline
    tramp_candidates = aligned_starts(
        spec.heap_start, spec.heap_end, pol.alignment, pol.size
    )

    best: int | None = None

    for combo in itertools.product(base_ids, repeat=len(emitters)):
        choices = {o.id: base_ids[0] for o in spec.objects}
        choices.update(dict(zip(emitters, combo)))

        # Slot width / disjointness feasibility for this base assignment.
        slot_ranges: dict[str, list[tuple[int, int]]] = {}
        slots_ok = True
        for r in spec.refs:
            width = base_map[choices[r.source]].bits // 8
            obj_size = object_map[r.source].size
            if r.slot + width > obj_size:
                slots_ok = False
                break
            lo, hi = r.slot, r.slot + width
            for prev_lo, prev_hi in slot_ranges.setdefault(r.source, []):
                if lo < prev_hi and prev_lo < hi:
                    slots_ok = False
            slot_ranges[r.source].append((lo, hi))
        if not slots_ok:
            continue

        address_tuples = itertools.product(*[domains[o.id] for o in movable])
        for values in address_tuples:
            addresses = {
                o.id: o.fixed_address
                for o in spec.objects
                if o.fixed_address is not None
            }
            addresses.update({o.id: a for o, a in zip(movable, values)})

            occupied = list(fixed_intervals)
            placement_ok = True
            for o in movable:
                a = addresses[o.id]
                if any(
                    intervals_overlap(a, a + o.size, s, e) for s, e in occupied
                ):
                    placement_ok = False
                    break
                occupied.append((a, a + o.size))
            if not placement_ok:
                continue

            demand_domains: list[list[int]] = []
            for r in spec.refs:
                base = base_map[choices[r.source]]
                target_addr = addresses[r.target]
                if is_narrow_reachable(target_addr, base.base, base.bits):
                    continue  # direct reference, no trampoline
                allowed = [
                    q
                    for q in tramp_candidates
                    if not any(
                        intervals_overlap(q, q + pol.size, s, e)
                        for s, e in occupied
                    )
                    and is_narrow_reachable(q, base.base, base.bits)
                ]
                demand_domains.append(allowed)

            # Exact trampoline packing for this object layout.
            def pack_tramps(index: int, used: list[tuple[int, int]]) -> bool:
                if index == len(demand_domains):
                    return True
                for q in demand_domains[index]:
                    cell = (q, q + pol.size)
                    if any(intervals_overlap(*cell, s, e) for s, e in used):
                        continue
                    used.append(cell)
                    if pack_tramps(index + 1, used):
                        return True
                    used.pop()
                return False

            if not pack_tramps(0, list(occupied)):
                continue

            cost = len(demand_domains) * pol.size
            if best is None or cost < best:
                best = cost

    return best


class TestDifferentialOptimality(unittest.TestCase):
    def test_fixed_seed_random_specs_match_oracle(self):
        for seed in range(40):
            rng = random.Random(1000 + seed)
            spec = _random_well_formed(rng)
            oracle_cost = brute_force_min_bytes(spec)
            if oracle_cost is None:
                with self.assertRaises(NoFeasibleLayout, msg=f"seed {seed}"):
                    plan_heap(spec)
                continue
            plan = plan_heap(spec)
            self.assertTrue(plan.optimal, msg=f"seed {seed} not marked optimal")
            self.assertEqual(
                plan.trampoline_bytes,
                oracle_cost,
                msg=(
                    f"seed {seed}: planner={plan.trampoline_bytes} "
                    f"oracle={oracle_cost}; objects="
                    f"{[(o.id, o.size, o.alignment, o.fixed_address) for o in spec.objects]} "
                    f"bases={[(b.id, b.base, b.bits) for b in spec.bases]} "
                    f"refs={[(r.id, r.source, r.target, r.slot) for r in spec.refs]}"
                ),
            )
            report = verify_relocation(spec, plan)
            self.assertTrue(report.ok, msg=f"seed {seed}: {report.summary()}")

    def test_tight_window_random_specs_match_oracle(self):
        # These instances have 8-bit windows covering only part of the heap,
        # so the optimum genuinely contains 1-4 trampoline cells.
        nonzero_seen = 0
        for seed in range(24):
            rng = random.Random(2000 + seed)
            spec = random_tight_spec(rng)
            oracle_cost = brute_force_min_bytes(spec)
            if oracle_cost is None:
                with self.assertRaises(NoFeasibleLayout, msg=f"tight seed {seed}"):
                    plan_heap(spec)
                continue
            plan = plan_heap(spec)
            self.assertTrue(plan.optimal, msg=f"tight seed {seed}")
            self.assertEqual(
                plan.trampoline_bytes,
                oracle_cost,
                msg=(
                    f"tight seed {seed}: planner={plan.trampoline_bytes} "
                    f"oracle={oracle_cost}"
                ),
            )
            if oracle_cost > 0:
                nonzero_seen += 1
            report = verify_relocation(spec, plan)
            self.assertTrue(report.ok, msg=f"tight seed {seed}: {report.summary()}")
        # The campaign must actually exercise the trampoline optimization.
        self.assertGreaterEqual(nonzero_seen, 3)

    def test_small_named_scenarios_match_oracle(self):
        for name in ("boundary8", "boundary_conflict", "mixed_widths"):
            spec = scenario(name)
            oracle_cost = brute_force_min_bytes(spec)
            plan = plan_heap(spec)
            self.assertEqual(plan.trampoline_bytes, oracle_cost, msg=name)
            self.assertTrue(plan.optimal)
            report = verify_relocation(spec, plan)
            self.assertTrue(report.ok, report.summary())


def _random_well_formed(rng: random.Random):
    """Local wrapper so the test can pin generator parameters."""
    from heap_planner.synthetic import random_spec

    return random_spec(rng)


if __name__ == "__main__":
    unittest.main(verbosity=2)
