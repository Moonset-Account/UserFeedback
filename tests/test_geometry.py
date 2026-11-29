"""Core geometry: window, stretch, padding, label projection in source time."""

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


def plan(**kwargs):
    base = dict(window_start_s=F(0), window_end_s=F(1), seed=7)
    base.update(kwargs)
    return AugmentPlan(**base)


class IdentityGeometryTest(unittest.TestCase):
    def test_untouched_sample_maps_labels_one_to_one(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            plan(),
            [Label("a", F(1, 10), F(3, 10))],
            AlignmentRule(100),
        )
        self.assertEqual(result.num_frames, 100)
        self.assertEqual(result.padding_frame_count, 0)
        self.assertEqual(result.loss_frame_count, 100)
        self.assertEqual(result.frames_for("a"), tuple(range(10, 30)))

    def test_output_span_equals_signal_span_without_padding(self):
        aug = project_sample(Sample(16000, 16000), plan(), [], AlignmentRule(100)).augmentation
        self.assertEqual(aug.signal_start_s, 0)
        self.assertEqual(aug.signal_end_s, 1)
        self.assertEqual(aug.output_duration_s, 1)


class StretchMappingTest(unittest.TestCase):
    def test_uniform_speed_halves_the_timeline(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            plan(segments=(StretchSegment(F(0), F(1), F(2)),)),
            [Label("a", F(2, 10), F(4, 10))],
            AlignmentRule(100),
        )
        self.assertEqual(result.num_frames, 50)
        # [0.2,0.4) at speed 2 -> [0.1,0.2) -> frames 10..19
        self.assertEqual(result.frames_for("a"), tuple(range(10, 20)))

    def test_piecewise_speed_across_a_segment_boundary(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            plan(
                segments=(
                    StretchSegment(F(0), F(1, 2), F(2)),
                    StretchSegment(F(1, 2), F(1), F(1, 2)),
                )
            ),
            [Label("cross", F(4, 10), F(6, 10))],
            AlignmentRule(100),
        )
        # 0.4 -> 0.2 ; 0.6 -> 0.25 + 0.1/0.5 = 0.45
        self.assertEqual(result.frames_for("cross"), tuple(range(20, 45)))
        self.assertEqual(result.num_frames, 125)

    def test_source_to_output_is_piecewise_continuous(self):
        sample = Sample(16000, 16000)
        aug = project_sample(
            sample,
            plan(
                lead_pad_s=F(1, 100),
                segments=(
                    StretchSegment(F(1, 4), F(1, 2), F(2)),
                    StretchSegment(F(1, 2), F(3, 4), F(4)),
                ),
            ),
            [],
            AlignmentRule(100),
        ).augmentation
        # pieces: [0,.25) speed 1 -> [0,.25); [.25,.5) speed 2 -> [.25,.375)
        self.assertEqual(aug.source_to_output(F(0)), F(1, 100))
        self.assertEqual(aug.source_to_output(F(1, 4)), F(26, 100))
        self.assertEqual(aug.source_to_output(F(1, 2)), F(1, 100) + F(3, 8))
        self.assertEqual(aug.source_to_output(F(3, 4)), F(1, 100) + F(3, 8) + F(1, 16))
        self.assertEqual(aug.source_to_output(F(1)), F(1, 100) + F(3, 8) + F(1, 16) + F(1, 4))
        # continuity: approaching the interior boundary from the left
        self.assertEqual(
            aug.source_to_output(F(1, 2) - F(1, 10**9)),
            F(1, 100) + F(3, 8) - F(1, 10**9) / 2,
        )


class WindowTruncationTest(unittest.TestCase):
    def setUp(self):
        self.sample = Sample(16000, 32000)  # 2 seconds
        self.base = AugmentPlan(
            seed=3,
            window_start_s=F(1, 2),
            window_end_s=F(3, 2),
        )

    def test_head_clipped_label_keeps_full_source_interval(self):
        result = project_sample(
            self.sample, self.base, [Label("h", F(3, 10), F(7, 10))], AlignmentRule(100)
        )
        frame_label = result.labels[0]
        self.assertTrue(frame_label.clipped_head)
        self.assertFalse(frame_label.clipped_tail)
        self.assertTrue(frame_label.narrowed)
        self.assertEqual(frame_label.source_start_s, F(3, 10))
        self.assertEqual(frame_label.source_end_s, F(7, 10))
        self.assertEqual(frame_label.projected.retained_start_s, F(1, 2))
        self.assertEqual(frame_label.augmented_start_s, F(0))
        self.assertEqual(frame_label.augmented_end_s, F(1, 5))
        self.assertEqual(frame_label.frames, tuple(range(0, 20)))

    def test_tail_clipped_label_keeps_full_source_interval(self):
        result = project_sample(
            self.sample, self.base, [Label("t", F(13, 10), F(18, 10))], AlignmentRule(100)
        )
        frame_label = result.labels[0]
        self.assertTrue(frame_label.clipped_tail)
        self.assertFalse(frame_label.clipped_head)
        self.assertEqual(frame_label.source_end_s, F(9, 5))
        self.assertEqual(frame_label.augmented_start_s, F(4, 5))
        self.assertEqual(frame_label.augmented_end_s, F(1))
        self.assertEqual(frame_label.frames, tuple(range(80, 100)))

    def test_label_touching_window_edges_is_not_narrowed(self):
        result = project_sample(
            self.sample, self.base, [Label("edge", F(1, 2), F(3, 2))], AlignmentRule(100)
        )
        frame_label = result.labels[0]
        self.assertFalse(frame_label.narrowed)
        self.assertFalse(frame_label.clipped_head)
        self.assertFalse(frame_label.clipped_tail)
        self.assertEqual(frame_label.frames, tuple(range(0, 100)))

    def test_label_entirely_outside_window_is_dropped_with_source_kept(self):
        result = project_sample(
            self.sample, self.base, [Label("gone", F(1, 10), F(4, 10))], AlignmentRule(100)
        )
        frame_label = result.labels[0]
        self.assertTrue(frame_label.dropped)
        self.assertFalse(frame_label.narrowed)
        self.assertEqual(frame_label.source_start_s, F(1, 10))
        self.assertEqual(frame_label.source_end_s, F(2, 5))
        self.assertEqual(frame_label.augmented_start_s, None)
        self.assertEqual(frame_label.frames, ())
        self.assertEqual(result.union_label_mask(), (False,) * 100)

    def test_label_starting_exactly_at_window_end_is_dropped(self):
        result = project_sample(
            self.sample, self.base, [Label("late", F(3, 2), F(16, 10))], AlignmentRule(100)
        )
        self.assertTrue(result.labels[0].dropped)

    def test_label_ending_exactly_at_window_start_is_dropped(self):
        result = project_sample(
            self.sample, self.base, [Label("early", F(1, 10), F(1, 2))], AlignmentRule(100)
        )
        self.assertTrue(result.labels[0].dropped)


class NarrowedStretchInteractionTest(unittest.TestCase):
    def test_truncation_then_stretch_is_applied_in_that_order(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            AugmentPlan(
                seed=1,
                window_start_s=F(1, 4),
                window_end_s=F(3, 4),
                segments=(StretchSegment(F(1, 4), F(3, 4), F(2)),),
            ),
            [Label("cut", F(0), F(1, 2))],
            AlignmentRule(100),
        )
        frame_label = result.labels[0]
        self.assertTrue(frame_label.clipped_head)
        self.assertEqual(frame_label.source_end_s, F(1, 2))
        # retained [0.25, 0.5) = 0.25s at speed 2 -> 0.125s
        self.assertEqual(frame_label.augmented_start_s, F(0))
        self.assertEqual(frame_label.augmented_end_s, F(1, 8))
        self.assertEqual(frame_label.frames, tuple(range(0, 12)) + (12,))

    def test_repeated_labels_get_independent_frames(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            plan(),
            [Label("x", F(0), F(1, 10)), Label("y", F(2, 10), F(3, 10))],
            AlignmentRule(100),
        )
        self.assertEqual(set(result.frames_for("x")), set(range(0, 10)))
        self.assertEqual(set(result.frames_for("y")), set(range(20, 30)))
        union = result.union_label_mask()
        self.assertEqual(sum(union), 20)


if __name__ == "__main__":
    unittest.main()
