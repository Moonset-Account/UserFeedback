"""Randomised property checks against an independent reference simulator."""

from __future__ import annotations

import random
import unittest
from fractions import Fraction
from fractions import Fraction as F

import support  # noqa: F401  (puts the repo root on sys.path)

from label_projection import (
    AlignmentRule,
    AugmentPlan,
    Label,
    Sample,
    StretchSegment,
    augment_sample,
    derive_seed,
    make_plan,
    project_batch,
    project_sample,
)

TICK = 1_000_000


def reference_map(window_start, pieces, t):
    """Recompute the source -> output map without reusing library internals."""

    offset = F(0)
    for seg_start, seg_end, speed in pieces:
        if t < seg_start:
            break
        if t <= seg_end:
            return offset + (t - seg_start) / speed
        offset += (seg_end - seg_start) / speed
    raise AssertionError("reference map fell off the end")


def build_pieces(window_start, window_end, segments):
    pieces = []
    cursor = window_start
    for seg in sorted(segments, key=lambda s: s.src_start_s):
        if seg.src_start_s > cursor:
            pieces.append((cursor, seg.src_start_s, F(1)))
        pieces.append((seg.src_start_s, seg.src_end_s, seg.speed))
        cursor = seg.src_end_s
    if cursor < window_end:
        pieces.append((cursor, window_end, F(1)))
    return pieces


class RandomGeometryPropertyTest(unittest.TestCase):
    def _random_case(self, rng):
        rate = rng.choice([8000, 16000, 22050, 44100, 48000])
        seconds = rng.choice([1, 2, 3])
        sample = Sample(rate, rate * seconds)
        duration_us = seconds * TICK
        crop_us = rng.randrange(TICK // 4, min(duration_us, 2 * TICK))
        start_us = rng.randrange(0, duration_us - crop_us + 1)
        lead_us = rng.randrange(0, TICK // 10 + 1)
        tail_us = rng.randrange(0, TICK // 10 + 1)
        segments = []
        cursor = start_us
        while cursor < start_us + crop_us:
            if rng.random() < 0.35:
                segment_us = rng.randrange(1, start_us + crop_us - cursor + 1)
                speed = Fraction(rng.randrange(1, 4001), 1000)
                segments.append(
                    StretchSegment(
                        Fraction(cursor, TICK),
                        Fraction(cursor + segment_us, TICK),
                        speed,
                    )
                )
                cursor += segment_us
            else:
                cursor += rng.randrange(1, 100_000)
        plan = AugmentPlan(
            seed=rng.randrange(0, 10**9),
            window_start_s=Fraction(start_us, TICK),
            window_end_s=Fraction(start_us + crop_us, TICK),
            lead_pad_s=Fraction(lead_us, TICK),
            tail_pad_s=Fraction(tail_us, TICK),
            segments=tuple(segments),
        )
        labels = []
        for index in range(rng.randrange(1, 6)):
            label_start_us = rng.randrange(0, duration_us)
            label_len_us = rng.choice([1, 10, 1000, 500_000, 1_000_000])
            label_end_us = min(duration_us, label_start_us + label_len_us)
            if label_end_us <= label_start_us:
                continue
            labels.append(
                Label(index, Fraction(label_start_us, TICK), Fraction(label_end_us, TICK))
            )
        alignment = AlignmentRule(rng.choice([50, 100, 200]))
        return sample, plan, labels, alignment

    def test_projected_times_match_reference_map(self):
        rng = random.Random(20261130)
        cases = 0
        for _ in range(200):
            sample, plan, labels, alignment = self._random_case(rng)
            augmentation = augment_sample(sample, plan, labels)
            pieces = build_pieces(
                plan.window_start_s, plan.window_end_s, plan.segments
            )
            for projected in augmentation.labels:
                if projected.dropped:
                    continue
                reference_start = plan.lead_pad_s + reference_map(
                    plan.window_start_s, pieces, projected.retained_start_s
                )
                reference_end = plan.lead_pad_s + reference_map(
                    plan.window_start_s, pieces, projected.retained_end_s
                )
                self.assertEqual(projected.augmented_start_s, reference_start)
                self.assertEqual(projected.augmented_end_s, reference_end)
                self.assertGreater(reference_end, reference_start)
            cases += 1
        self.assertEqual(cases, 200)

    def test_masks_and_labels_are_mutually_consistent(self):
        rng = random.Random(7)
        for _ in range(200):
            sample, plan, labels, alignment = self._random_case(rng)
            result = project_sample(sample, plan, labels, alignment)
            self.assertGreaterEqual(result.num_frames, 1)
            for k in range(result.num_frames):
                flags = (
                    result.padding_mask[k]
                    + result.loss_mask[k]
                    + result.partial_mask[k]
                )
                self.assertEqual(flags, 1, msg=f"frame {k}")
            covered = result.union_label_mask()
            for k, is_covered in enumerate(covered):
                if is_covered:
                    self.assertFalse(
                        result.padding_mask[k],
                        msg=f"label reached padding frame {k}",
                    )
            for frame_label in result.labels:
                if frame_label.frames:
                    self.assertEqual(
                        frame_label.frames,
                        tuple(sorted(frame_label.frames)),
                        msg="frames must be increasing",
                    )
                    self.assertEqual(
                        len(set(frame_label.frames)), len(frame_label.frames)
                    )

    def test_projection_is_pure_and_repeatable(self):
        rng = random.Random(31)
        for _ in range(50):
            sample, plan, labels, alignment = self._random_case(rng)
            first = project_sample(sample, plan, labels, alignment)
            second = project_sample(sample, plan, labels, alignment)
            self.assertEqual(first, second)


class ValidationTest(unittest.TestCase):
    def test_segment_outside_window_rejected(self):
        with self.assertRaises(Exception):
            AugmentPlan(
                seed=1, window_start_s=F(1, 2), window_end_s=F(1),
                segments=(StretchSegment(F(0), F(1, 2), F(2)),),
            )

    def test_overlapping_segments_rejected(self):
        with self.assertRaises(Exception):
            AugmentPlan(
                seed=1, window_start_s=F(0), window_end_s=F(1),
                segments=(
                    StretchSegment(F(0), F(3, 4), F(2)),
                    StretchSegment(F(1, 2), F(1), F(2)),
                ),
            )

    def test_zero_speed_rejected(self):
        with self.assertRaises(Exception):
            StretchSegment(F(0), F(1), F(0))

    def test_window_beyond_sample_rejected(self):
        with self.assertRaises(Exception):
            project_sample(
                Sample(16000, 16000),
                AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(2)),
                [],
                AlignmentRule(100),
            )

    def test_label_beyond_sample_rejected(self):
        with self.assertRaises(Exception):
            project_sample(
                Sample(16000, 16000),
                AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
                [Label("bad", F(0), F(2))],
                AlignmentRule(100),
            )

    def test_label_with_zero_extent_rejected(self):
        with self.assertRaises(Exception):
            Label("bad", F(1, 4), F(1, 4))

    def test_sample_rejects_bad_rate(self):
        with self.assertRaises(Exception):
            Sample(0, 100)
        with self.assertRaises(Exception):
            Sample(16000, 0)

    def test_negative_padding_rejected(self):
        with self.assertRaises(Exception):
            AugmentPlan(
                seed=1, window_start_s=F(0), window_end_s=F(1), lead_pad_s=F(-1, 10)
            )


if __name__ == "__main__":
    unittest.main()


class LabelIdentityTest(unittest.TestCase):
    def test_duplicate_label_ids_rejected(self):
        sample = Sample(16000, 16000)
        with self.assertRaises(Exception):
            project_sample(
                sample,
                AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
                [Label("dup", F(0), F(1, 10)), Label("dup", F(2, 10), F(3, 10))],
                AlignmentRule(100),
            )

    def test_unknown_label_id_raises_key_error(self):
        result = project_sample(
            Sample(16000, 16000),
            AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
            [Label("a", F(0), F(1, 10))],
            AlignmentRule(100),
        )
        with self.assertRaises(KeyError):
            result.frames_for("missing")


class SeededGeneratorPropertyTest(unittest.TestCase):
    """End-to-end stress using the public seeded generator on mixed rates."""

    def test_seeded_plans_are_valid_and_masks_partition(self):
        rates = [8000, 16000, 22050, 44100, 48000]
        samples = [Sample(rate, rate * 2, f"s{rate}") for rate in rates]
        items = []
        for index, sample in enumerate(samples):
            plan = make_plan(
                sample,
                seed=derive_seed(123, index),
                crop_duration_range_s=(F(1, 2), F(3, 2)),
                lead_pad_range_s=(0, F(1, 5)),
                tail_pad_range_s=(0, F(1, 5)),
                num_segments=3,
                speed_range=(F(1, 2), F(2)),
            )
            labels = [
                Label("a", F(0), F(1, 10)),
                Label("b", F(1, 2), F(1, 2) + F(1, 10**6)),
                Label("c", F(1, 4), F(3, 4)),
            ]
            items.append((sample, plan, labels))
        results = project_batch(items, AlignmentRule(100))
        self.assertEqual(len(results), 5)
        for result in results:
            for k in range(result.num_frames):
                self.assertEqual(
                    result.padding_mask[k]
                    + result.loss_mask[k]
                    + result.partial_mask[k],
                    1,
                )
            for frame_label in result.labels:
                for k in frame_label.frames:
                    self.assertFalse(result.padding_mask[k])
