"""Determinism: seeded plans, repeat augmentation, batch reproducibility."""

from __future__ import annotations

import unittest
from fractions import Fraction as F

import support  # noqa: F401  (puts the repo root on sys.path)

from label_projection import (
    AlignmentRule,
    AugmentPlan,
    Label,
    Sample,
    StretchSegment,
    derive_seed,
    make_plan,
    make_plans,
    project_batch,
    project_sample,
)


def fingerprint(result):
    """Everything a training step would consume, as hashable data."""

    return (
        result.num_frames,
        result.padding_mask,
        result.loss_mask,
        result.partial_mask,
        result.regions,
        result.sample.name,
        result.plan,
        tuple(
            (
                fl.label_id,
                fl.frames,
                fl.source_start_s,
                fl.source_end_s,
                fl.augmented_start_s,
                fl.augmented_end_s,
                fl.grid_clipped,
            )
            for fl in result.labels
        ),
    )


class MakePlanDeterminismTest(unittest.TestCase):
    def setUp(self):
        self.sample = Sample(44100, 44100 * 3, "s")

    def test_same_seed_produces_equal_plans(self):
        kwargs = dict(
            seed=1234,
            crop_duration_range_s=(F(1, 2), F(2)),
            lead_pad_range_s=(0, F(1, 10)),
            tail_pad_range_s=(0, F(1, 10)),
            num_segments=3,
            speed_range=(F(4, 5), F(6, 5)),
        )
        first = make_plan(self.sample, **kwargs)
        second = make_plan(self.sample, **kwargs)
        self.assertEqual(first, second)

    def test_different_seeds_produce_different_plans(self):
        kwargs = dict(
            crop_duration_range_s=(F(1, 2), F(2)),
            lead_pad_range_s=(0, F(1, 10)),
            tail_pad_range_s=(0, F(1, 10)),
            num_segments=3,
            speed_range=(F(4, 5), F(6, 5)),
        )
        plans = {make_plan(self.sample, seed=s, **kwargs) for s in range(20)}
        self.assertGreater(len(plans), 15)

    def test_derived_seed_is_stable_and_distinct(self):
        seeds = [derive_seed(2024, i) for i in range(8)]
        self.assertEqual(seeds, [derive_seed(2024, i) for i in range(8)])
        self.assertEqual(len(set(seeds)), 8)
        self.assertNotEqual(seeds[0], seeds[1])

    def test_derived_seeds_give_independent_plans(self):
        kwargs = dict(crop_duration_range_s=(F(1, 2), F(2)), num_segments=2)
        plans = [
            make_plan(self.sample, seed=derive_seed(77, i), **kwargs)
            for i in range(4)
        ]
        self.assertEqual(len(set(plans)), 4)

    def test_plan_is_self_consistent_on_the_decided_grid(self):
        plan = make_plan(
            self.sample,
            seed=99,
            crop_duration_range_s=(F(1, 2), F(2)),
            lead_pad_range_s=(0, F(1, 10)),
            tail_pad_range_s=(0, F(1, 10)),
            num_segments=4,
            speed_range=(F(1, 2), F(2)),
        )
        # Every drawn time lies on the 1 us tick grid.
        for value in (
            plan.window_start_s,
            plan.window_end_s,
            plan.lead_pad_s,
            plan.tail_pad_s,
        ):
            self.assertEqual((value * 1_000_000).denominator, 1)
        total = F(0)
        cursor = plan.window_start_s
        for seg in plan.segments:
            self.assertEqual(seg.src_start_s, cursor)
            total += (seg.src_end_s - seg.src_start_s) / seg.speed
            cursor = seg.src_end_s
        self.assertEqual(cursor, plan.window_end_s)
        self.assertGreater(total, 0)
        self.assertLessEqual(
            plan.window_end_s - plan.window_start_s, self.sample.duration_s
        )

    def test_plans_helper_keeps_one_plan_per_sample(self):
        samples = [Sample(48000, 48000, "a"), Sample(16000, 16000, "b")]
        plans = make_plans(samples, [11, 22], crop_duration_range_s=(F(1, 2), 1))
        self.assertEqual(len(plans), 2)
        self.assertEqual(plans[0], make_plan(samples[0], seed=11,
                                             crop_duration_range_s=(F(1, 2), 1)))
        self.assertEqual(plans[1], make_plan(samples[1], seed=22,
                                             crop_duration_range_s=(F(1, 2), 1)))
        with self.assertRaises(Exception):
            make_plans(samples, [1])

    def test_make_plan_rejects_crop_larger_than_sample(self):
        with self.assertRaises(Exception):
            make_plan(Sample(8000, 8000), seed=1, crop_duration_s=2)

    def test_make_plan_rejects_narrow_duration_range(self):
        with self.assertRaises(Exception):
            make_plan(
                self.sample, seed=1,
                crop_duration_range_s=(F(1, 2), F(1, 2)),
                lead_pad_range_s=(F(1, 10**9), F(2, 10**9)),
            )


class IdentityGeometry:
    """A fixed, hand-built augmentation used across repeat-run checks."""

    def __init__(self):
        self.sample = Sample(22050, 22050 * 2, "fixed")
        self.plan = AugmentPlan(
            seed=5,
            window_start_s=F(1, 4),
            window_end_s=F(7, 4),
            lead_pad_s=F(1, 50),
            tail_pad_s=F(3, 100),
            segments=(
                StretchSegment(F(1, 4), F(3, 4), F(3, 2)),
                StretchSegment(F(1), F(3, 2), F(1, 2)),
            ),
        )
        self.labels = [
            Label("head_clip", F(1, 10), F(1, 2)),
            Label("inside", F(1, 2), F(1)),
            Label("tail_clip", F(3, 2), F(9, 5)),
            Label("dropped", F(0), F(1, 10)),
            Label("tiny", F(1, 4), F(1, 4) + F(1, 10**6)),
        ]
        self.alignment = AlignmentRule(50)


class RepeatAugmentationTest(unittest.TestCase):
    def test_rebuilding_plan_from_the_same_seed_is_bit_identical(self):
        geo = IdentityGeometry()
        spec = dict(
            crop_duration_range_s=(F(1, 4), F(3, 4)),
            lead_pad_range_s=(0, F(1, 20)),
            tail_pad_range_s=(0, F(1, 20)),
            num_segments=2,
            speed_range=(F(1, 2), F(2)),
        )
        base = make_plan(geo.sample, seed=4242, **spec)
        labels = [
            Label("a", F(1, 10), F(3, 10)),
            Label("b", F(1, 2), F(3, 5)),
        ]
        runs = [
            project_sample(
                geo.sample, make_plan(geo.sample, seed=4242, **spec), labels,
                geo.alignment,
            )
            for _ in range(5)
        ]
        self.assertEqual(base, make_plan(geo.sample, seed=4242, **spec))
        fingerprints = {fingerprint(r) for r in runs}
        self.assertEqual(len(fingerprints), 1)

    def test_repeat_runs_are_equal_object_and_field_level(self):
        geo = IdentityGeometry()
        a = project_sample(geo.sample, geo.plan, geo.labels, geo.alignment)
        b = project_sample(geo.sample, geo.plan, geo.labels, geo.alignment)
        self.assertEqual(a, b)
        self.assertEqual(fingerprint(a), fingerprint(b))
        self.assertIsNot(a, b)

    def test_mutating_input_label_list_does_not_affect_a_prior_run(self):
        geo = IdentityGeometry()
        labels = list(geo.labels)
        first = project_sample(geo.sample, geo.plan, labels, geo.alignment)
        labels.append(Label("late", F(1), F(2)))
        self.assertEqual(len(first.labels), 5)

    def test_plans_are_hashable_value_objects(self):
        geo = IdentityGeometry()
        self.assertEqual(hash(geo.plan), hash(project_sample(
            geo.sample, geo.plan, [], geo.alignment).plan))
        with self.assertRaises(Exception):
            geo.plan.segments[0].__setattr__("speed", F(3))

    def test_batch_repeat_is_deterministic_across_mixed_rates(self):
        samples = [
            Sample(48000, 48000 * 2, "48k"),
            Sample(16000, 16000 * 2, "16k"),
            Sample(22050, 22050 * 2, "22k"),
        ]
        labels = [Label("x", F(1, 4), F(3, 4)) for _ in samples]
        plans = [
            make_plan(s, seed=derive_seed(9, i), crop_duration_range_s=(1, 1),
                      lead_pad_range_s=(0, F(1, 10)), num_segments=1,
                      speed_range=(F(3, 4), F(5, 4)))
            for i, s in enumerate(samples)
        ]
        alignment = AlignmentRule(100)
        items = list(zip(samples, plans, ([label] for label in labels)))
        first = project_batch(items, alignment)
        second = project_batch(items, alignment)
        self.assertEqual([fingerprint(r) for r in first], [fingerprint(r) for r in second])


if __name__ == "__main__":
    unittest.main()


class GoldenReproducibilityTest(unittest.TestCase):
    """Pinned values: a change here means seeded output changed for users."""

    def test_derive_seed_matches_pinned_values(self):
        self.assertEqual(
            [derive_seed(2024, i) for i in range(5)],
            [
                6684917781419641005,
                2860298816781126739,
                2993697784105532843,
                2004128247222000980,
                2393105645060528280,
            ],
        )

    def test_seeded_plan_and_projection_match_pinned_digest(self):
        import hashlib

        sample = Sample(44100, 44100 * 3)
        plan = make_plan(
            sample,
            seed=99,
            crop_duration_range_s=(0.5, 2),
            lead_pad_range_s=(0, 0.1),
            tail_pad_range_s=(0, 0.1),
            num_segments=3,
            speed_range=(0.8, 1.2),
        )
        result = project_sample(
            sample,
            plan,
            [Label("x", F(1, 2), F(9, 10)), Label("y", F(0), F(1, 3))],
            AlignmentRule(100),
        )
        blob = repr(
            (
                plan,
                result.padding_mask,
                result.loss_mask,
                result.partial_mask,
                [(fl.label_id, fl.frames) for fl in result.labels],
            )
        ).encode()
        self.assertEqual(
            hashlib.sha256(blob).hexdigest()[:32], "35aad3a02d95d6f05ef88b19971aff09"
        )
