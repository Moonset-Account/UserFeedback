"""End-to-end: tiny boundary labels inside a padded, stretched crop.

These tests combine everything the module must get right at once -- random
crop, time stretch, lead/tail padding, microsecond labels sitting exactly on
frame edges, and repeated augmentation -- and assert hand-computed frames.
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
    project_batch,
    project_sample,
)

US = F(1, 10**6)


class PaddedUniformStretchScenario(unittest.TestCase):
    """3 s at 16 kHz; crop 1 s; whole crop at speed 2; pads on both sides."""

    def setUp(self):
        self.sample = Sample(16000, 48000, "uniform")
        self.plan = AugmentPlan(
            seed=2026,
            window_start_s=F(1),
            window_end_s=F(2),
            lead_pad_s=F(5, 100),
            tail_pad_s=F(7, 100),
            segments=(StretchSegment(F(1), F(2), F(2)),),
        )
        self.alignment = AlignmentRule(100)
        self.labels = [
            Label("crop_start_tiny", F(1), F(1) + US),
            Label("crop_end_tiny", F(2) - US, F(2)),
            Label("past_crop_tiny", F(2), F(2) + US),
            Label("before_crop_tiny", F(1) - US, F(1)),
            Label("span", F(14, 10), F(16, 10)),
        ]

    def test_geometry_in_seconds(self):
        aug = project_sample(
            self.sample, self.plan, self.labels, self.alignment
        ).augmentation
        self.assertEqual(aug.signal_start_s, F(5, 100))
        self.assertEqual(aug.signal_end_s, F(55, 100))
        self.assertEqual(aug.output_duration_s, F(62, 100))
        self.assertEqual(aug.source_to_output(F(1)), F(5, 100))
        self.assertEqual(aug.source_to_output(F(2)), F(55, 100))
        self.assertEqual(aug.source_to_output(F(3, 2)), F(30, 100))

    def test_padding_and_loss_masks(self):
        result = project_sample(self.sample, self.plan, self.labels, self.alignment)
        self.assertEqual(result.num_frames, 62)
        self.assertEqual(result.padding_mask[:5], (True,) * 5)
        self.assertEqual(result.padding_mask[5:55], (False,) * 50)
        self.assertEqual(result.padding_mask[55:], (True,) * 7)
        self.assertEqual(result.loss_frame_count, 50)
        self.assertEqual(result.partial_frame_count, 0)
        self.assertEqual(result.regions[:5], ("lead_pad",) * 5)
        self.assertEqual(result.regions[5], "signal")
        self.assertEqual(result.regions[54], "signal")
        self.assertEqual(result.regions[55], "tail_pad")

    def test_boundary_labels_land_on_the_expected_frames(self):
        result = project_sample(self.sample, self.plan, self.labels, self.alignment)
        self.assertEqual(result.frames_for("crop_start_tiny"), (5,))
        self.assertEqual(result.frames_for("crop_end_tiny"), (54,))
        self.assertEqual(result.frames_for("span"), tuple(range(25, 35)))

    def test_tiny_labels_outside_the_crop_keep_their_source(self):
        result = project_sample(self.sample, self.plan, self.labels, self.alignment)
        past = result.labels[2]
        before = result.labels[3]
        self.assertTrue(past.dropped)
        self.assertTrue(before.dropped)
        self.assertEqual((past.source_start_s, past.source_end_s), (F(2), F(2) + US))
        self.assertEqual(
            (before.source_start_s, before.source_end_s), (F(1) - US, F(1))
        )
        self.assertEqual(result.frames_for("past_crop_tiny"), ())
        self.assertEqual(result.frames_for("before_crop_tiny"), ())

    def test_label_masks_never_include_padding_frames(self):
        result = project_sample(self.sample, self.plan, self.labels, self.alignment)
        covered = result.union_label_mask()
        for k, hit in enumerate(covered):
            if hit:
                self.assertFalse(result.padding_mask[k], msg=f"frame {k}")
        self.assertEqual(
            sorted(set(result.frames_for("span"))
                   | set(result.frames_for("crop_start_tiny"))
                   | set(result.frames_for("crop_end_tiny"))),
            [5, *range(25, 35), 54],
        )

    def test_repeated_augmentation_is_identical(self):
        first = project_sample(self.sample, self.plan, self.labels, self.alignment)
        second = project_sample(self.sample, self.plan, self.labels, self.alignment)
        self.assertEqual(first, second)
        self.assertEqual(first.padding_mask, second.padding_mask)
        self.assertEqual(first.loss_mask, second.loss_mask)
        self.assertEqual(
            [fl.frames for fl in first.labels], [fl.frames for fl in second.labels]
        )


class PaddedMixedStretchScenario(unittest.TestCase):
    """A crop straddling two stretch segments, with padded ends."""

    def setUp(self):
        self.sample = Sample(16000, 48000, "mixed")
        self.plan = AugmentPlan(
            seed=17,
            window_start_s=F(1, 2),
            window_end_s=F(3, 2),
            lead_pad_s=F(1, 10),
            tail_pad_s=F(1, 10),
            segments=(
                StretchSegment(F(1, 2), F(1), F(1, 2)),
                StretchSegment(F(1), F(3, 2), F(2)),
            ),
        )
        self.alignment = AlignmentRule(100)
        self.labels = [
            Label("head_narrowed", F(1, 4), F(3, 4)),
            Label("crosses_segment", F(9, 10), F(12, 10)),
            Label("tail_narrowed", F(14, 10), F(17, 10)),
        ]

    def test_signal_span_and_frame_count(self):
        result = project_sample(self.sample, self.plan, self.labels, self.alignment)
        aug = result.augmentation
        # 0.5 s at speed 1/2 -> 1.0 s ; 0.5 s at speed 2 -> 0.25 s
        self.assertEqual(aug.signal_start_s, F(1, 10))
        self.assertEqual(aug.signal_end_s, F(135, 100))
        self.assertEqual(aug.output_duration_s, F(145, 100))
        self.assertEqual(result.num_frames, 145)
        self.assertEqual(result.padding_frame_count, 20)
        self.assertEqual(result.loss_frame_count, 125)

    def test_narrowed_labels_keep_source_and_stretch_correctly(self):
        result = project_sample(self.sample, self.plan, self.labels, self.alignment)
        head = result.labels[0]
        self.assertTrue(head.clipped_head)
        self.assertTrue(head.narrowed)
        self.assertEqual((head.source_start_s, head.source_end_s), (F(1, 4), F(3, 4)))
        self.assertEqual((head.augmented_start_s, head.augmented_end_s), (F(1, 10), F(6, 10)))
        self.assertEqual(head.frames, tuple(range(10, 60)))

        tail = result.labels[2]
        self.assertTrue(tail.clipped_tail)
        self.assertTrue(tail.narrowed)
        self.assertEqual((tail.source_start_s, tail.source_end_s), (F(14, 10), F(17, 10)))
        self.assertEqual((tail.augmented_start_s, tail.augmented_end_s), (F(130, 100), F(135, 100)))
        self.assertEqual(tail.frames, tuple(range(130, 135)))

    def test_label_crossing_the_speed_boundary_maps_both_pieces(self):
        result = project_sample(self.sample, self.plan, self.labels, self.alignment)
        cross = result.labels[1]
        self.assertFalse(cross.narrowed)
        self.assertEqual((cross.augmented_start_s, cross.augmented_end_s), (F(9, 10), F(120, 100)))
        self.assertEqual(cross.frames, tuple(range(90, 120)))

    def test_masks_partition_and_exclude_labels(self):
        result = project_sample(self.sample, self.plan, self.labels, self.alignment)
        for k in range(result.num_frames):
            self.assertEqual(
                result.padding_mask[k]
                + result.loss_mask[k]
                + result.partial_mask[k],
                1,
                msg=f"frame {k}",
            )
        covered = result.union_label_mask()
        for k in (0, 5, 9, 135, 144):
            self.assertTrue(result.padding_mask[k], msg=f"frame {k} should be padding")
            self.assertFalse(covered[k], msg=f"frame {k} should carry no label")

    def test_batch_of_mixed_rates_matches_single_sample_runs(self):
        hi = Sample(48000, 48000 * 3, "hi")
        lo = Sample(8000, 8000 * 3, "lo")
        labels = [Label("x", F(9, 10), F(12, 10)), Label("y", F(1, 4), F(3, 4))]
        results = project_batch(
            [(hi, self.plan, labels), (lo, self.plan, labels)],
            self.alignment,
        )
        for sample, result in zip((hi, lo), results):
            single = project_sample(sample, self.plan, labels, self.alignment)
            self.assertEqual(result, single)
        self.assertEqual(results[0].frames_for("x"), results[1].frames_for("x"))
        self.assertEqual(results[0].frames_for("y"), results[1].frames_for("y"))
        self.assertEqual(results[0].padding_mask, results[1].padding_mask)


class GridOriginScenario(unittest.TestCase):
    def test_label_overlapping_the_ungridded_head_is_flagged(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
            [Label("head", F(0), F(2, 100))],
            AlignmentRule(100, grid_origin_s=F(5, 1000)),
        )
        frame_label = result.labels[0]
        self.assertTrue(frame_label.grid_clipped)
        # frame -1 (covering [-0.005, 0.005)) is off-grid; frames 0,1 remain.
        self.assertEqual(frame_label.frames, (0, 1))

    def test_labels_fully_inside_the_grid_are_not_clipped(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
            [Label("mid", F(1, 10), F(2, 10))],
            AlignmentRule(100, grid_origin_s=F(5, 1000)),
        )
        self.assertFalse(result.labels[0].grid_clipped)


if __name__ == "__main__":
    unittest.main()
