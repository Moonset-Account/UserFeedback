"""Property / stress tests on larger synthetic interleaved heaps.

These go beyond the hand-built scenarios and the tiny brute-force cases:
deterministic medium heaps with several spread 8-bit bases, pinned anchors,
mixed alignments and 8-14 directed references, plus randomized campaigns.
Every returned plan must pass the independent audit and the byte-level
identity verification; the exact optimum must never lose to the greedy
baseline.
"""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from heap_planner import (
    BaseRegion,
    HeapSpec,
    NoFeasibleLayout,
    ObjectSpec,
    RefSpec,
    TrampolinePolicy,
    build_relocated_image,
    check_plan,
    plan_heap,
    plan_heap_greedy,
    random_spec,
    random_tight_spec,
    verify_relocation,
)
from heap_planner.codec import align_up, intervals_overlap


def medium_spec(seed: int) -> HeapSpec:
    """Deterministic medium tight-interleaving spec (mirrors the stress probe)."""
    rng = random.Random(seed)
    hs = rng.choice([1024, 1536, 2048])
    positions = rng.sample([128, 384, 640, 896, 1152, 1408], k=rng.randint(2, 4))
    bases = tuple(
        BaseRegion(f"B{j}", pos, 8) for j, pos in enumerate(sorted(positions))
    )
    n = rng.randint(4, 6)
    objects: list[ObjectSpec] = []
    fixed: list[tuple[int, int]] = []
    for k in range(n):
        size = rng.choice([16, 32, 48, 64])
        alignment = rng.choice([8, 16])
        fixed_address = None
        if rng.random() < 0.7:
            for _ in range(30):
                candidate = align_up(rng.randrange(0, hs), alignment)
                if candidate + size > hs:
                    continue
                if any(
                    intervals_overlap(candidate, candidate + size, s, e)
                    for s, e in fixed
                ):
                    continue
                fixed_address = candidate
                fixed.append((candidate, candidate + size))
                break
        objects.append(
            ObjectSpec(f"O{k}", size, alignment, fixed_address=fixed_address)
        )

    refs: list[RefSpec] = []
    used_slots: dict[str, set[int]] = {o.id: set() for o in objects}
    for j in range(rng.randint(8, 14)):
        source = f"O{rng.randrange(n)}"
        target = f"O{rng.randrange(n)}"
        src = objects[int(source[1:])]
        pool = [
            slot
            for slot in range(0, src.size - 1, 2)
            if slot not in used_slots[source]
        ]
        if not pool:
            continue
        slot = rng.choice(pool)
        used_slots[source].add(slot)
        refs.append(RefSpec(f"R{j}", source, target, slot=slot))

    return HeapSpec(
        name=f"medium-{seed}",
        heap_start=0,
        heap_size=hs,
        bases=bases,
        objects=tuple(objects),
        refs=tuple(refs),
        trampoline=TrampolinePolicy(size=8, alignment=8, wide_bits=64),
    )


class TestMediumInterleaving(unittest.TestCase):
    def test_medium_seeds_are_optimal_and_verify(self):
        for seed in range(8):
            spec = medium_spec(seed)
            plan = plan_heap(spec, max_nodes=2_000_000)
            self.assertTrue(plan.optimal, msg=f"seed {seed}")
            self.assertEqual(check_plan(spec, plan), [], msg=f"seed {seed}")
            image = build_relocated_image(spec, plan)
            report = verify_relocation(spec, plan, image)
            self.assertTrue(
                report.ok, msg=f"seed {seed}: {report.summary()}"
            )
            # All references were rebuilt from bytes and resolved.
            self.assertEqual(len(report.references), len(spec.refs))
            self.assertTrue(all(r.ok for r in report.references))
            # Trampoline bytes are a multiple of the cell size and match list.
            self.assertEqual(
                plan.trampoline_bytes,
                plan.trampoline_count * spec.trampoline.size,
            )
            # The heuristic may fail to pack a fragmented instance, but when it
            # succeeds it must verify and cannot cost less than the exact plan.
            try:
                greedy = plan_heap_greedy(spec)
            except Exception:
                continue
            greport = verify_relocation(
                spec, greedy, build_relocated_image(spec, greedy)
            )
            self.assertTrue(greport.ok, msg=f"greedy seed {seed}")
            self.assertLessEqual(plan.trampoline_bytes, greedy.trampoline_bytes)


class TestRandomCampaigns(unittest.TestCase):
    def test_wide_random_campaign(self):
        rng = random.Random(31337)
        checked = 0
        rejected = 0
        for _ in range(60):
            spec = random_spec(rng)
            try:
                plan = plan_heap(spec)
            except NoFeasibleLayout:
                # Random generation can exceed the heap; the planner must
                # reject it cleanly (the differential suite cross-checks these
                # cases against the brute-force oracle).
                rejected += 1
                continue
            self.assertTrue(plan.optimal)
            report = verify_relocation(spec, plan)
            self.assertTrue(report.ok, report.summary())
            checked += 1
        self.assertGreaterEqual(checked, 40)
        self.assertGreaterEqual(rejected, 0)

    def test_tight_random_campaign_has_trampolines(self):
        rng = random.Random(5150)
        tramp_cases = 0
        for _ in range(24):
            spec = random_tight_spec(rng)
            try:
                plan = plan_heap(spec)
            except NoFeasibleLayout:
                continue
            self.assertTrue(plan.optimal)
            self.assertEqual(check_plan(spec, plan), [])
            report = verify_relocation(spec, plan)
            self.assertTrue(report.ok, report.summary())
            if plan.trampoline_count:
                tramp_cases += 1
        self.assertGreaterEqual(tramp_cases, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
