"""Second, independent check of padding geometry at coarse and fine rates.

Kept deliberately separate from ``test_frames`` so the same invariants are
stated twice, in different terms (frame intervals vs. region strings).
"""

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
    project_sample,
)


def plan(seconds_end, **kwargs):
    base = dict(seed=11, window_start_s=F(0), window_end_s=F(seconds_end))
    base.update(kwargs)
    return AugmentPlan(**base)


class PaddingIsolationTest(unittest.TestCase):
    def test_pad_frames_are_exactly_frames_outside_the_signal_span(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            plan(1, lead_pad_s=F(3, 100), tail_pad_s=F(4, 100)),
            [],
            AlignmentRule(100),
        )
        start, end = result.augmentation.signal_start_s, result.augmentation.signal_end_s
        for k in range(result.num_frames):
            a, b = result.frame_interval(k)
            outside = b <= start or a >= end
            self.assertEqual(result.padding_mask[k], outside, msg=f"frame {k}")

    def test_regions_agree_with_masks(self):
        sample = Sample(16000, 48000)
        result = project_sample(
            sample,
            plan(2, lead_pad_s=F(1, 10), tail_pad_s=F(1, 10)),
            [],
            AlignmentRule(100),
        )
        for k, region in enumerate(result.regions):
            if region == "signal":
                self.assertFalse(result.padding_mask[k])
            else:
                self.assertTrue(result.padding_mask[k], msg=f"frame {k}")

    def test_loss_is_strict_subset_of_signal(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample, plan(1, lead_pad_s=F(1, 200), tail_pad_s=F(1, 200)),
            [], AlignmentRule(100),
        )
        for k in range(result.num_frames):
            if result.loss_mask[k]:
                self.assertEqual(result.regions[k], "signal")
                self.assertFalse(result.padding_mask[k])
                self.assertFalse(result.partial_mask[k])

    def test_no_padding_means_every_frame_is_loss_or_partial(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample, plan(1), [], AlignmentRule(100)
        )
        self.assertEqual(result.padding_frame_count, 0)
        self.assertEqual(result.loss_frame_count, 100)

    def test_aligned_padding_adds_no_partial_frames(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            plan(1, lead_pad_s=F(1, 10), tail_pad_s=F(1, 10)),
            [],
            AlignmentRule(100),
        )
        self.assertEqual(result.partial_frame_count, 0)
        self.assertEqual(result.padding_frame_count, 20)


class CoarseGridTest(unittest.TestCase):
    def test_single_frame_signal(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            AugmentPlan(
                seed=1, window_start_s=F(1, 4), window_end_s=F(1, 2),
                lead_pad_s=F(1, 4), tail_pad_s=F(1, 4),
            ),
            [],
            AlignmentRule(1),
        )
        self.assertEqual(result.num_frames, 1)
        self.assertEqual(result.partial_frame_count, 1)
        self.assertEqual(result.padding_frame_count, 0)
        self.assertEqual(result.loss_frame_count, 0)

    def test_tiny_label_on_a_coarse_grid_occupies_one_frame(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample, plan(1), [Label("t", F(49, 100), F(49, 100) + F(1, 10**6))],
            AlignmentRule(2),
        )
        self.assertEqual(result.frames_for("t"), (0,))

    def test_label_across_coarse_frame_boundary_occupies_two(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample, plan(1), [Label("t", F(49, 100), F(51, 100))],
            AlignmentRule(2),
        )
        self.assertEqual(result.frames_for("t"), (0, 1))


class StretchAndPadCombinationTest(unittest.TestCase):
    def test_pad_length_is_unaffected_by_speed(self):
        sample = Sample(16000, 16000)
        plain = project_sample(
            sample,
            AugmentPlan(
                seed=1, window_start_s=F(0), window_end_s=F(1),
                lead_pad_s=F(1, 10), tail_pad_s=F(1, 10),
            ),
            [], AlignmentRule(100),
        )
        fast = project_sample(
            sample,
            AugmentPlan(
                seed=1, window_start_s=F(0), window_end_s=F(1),
                lead_pad_s=F(1, 10), tail_pad_s=F(1, 10),
                segments=(StretchSegment(F(0), F(1), F(2)),),
            ),
            [], AlignmentRule(100),
        )
        # Pads stay 10 frames each; only the signal span shrinks (100 -> 50).
        self.assertEqual(plain.padding_mask[:10], fast.padding_mask[:10])
        self.assertEqual(plain.padding_mask[-10:], fast.padding_mask[-10:])
        self.assertEqual(fast.num_frames, 70)
        self.assertEqual(fast.padding_frame_count, 20)
        self.assertEqual(fast.loss_frame_count, 50)


if __name__ == "__main__":
    unittest.main()
