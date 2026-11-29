"""Edge cases: signals shorter than a frame, residual slivers, odd rates."""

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
    make_plan,
    project_sample,
)
from support import brute_force_frames

US = F(1, 10**6)


class SubFrameSignalTest(unittest.TestCase):
    def test_signal_shorter_than_one_frame_still_produces_a_partial_frame(self):
        sample = Sample(16000, 1)  # 1/16000 s
        result = project_sample(
            sample,
            AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1, 16000)),
            [Label("all", F(0), F(1, 16000))],
            AlignmentRule(100),
        )
        self.assertEqual(result.num_frames, 1)
        self.assertTrue(result.partial_mask[0])
        self.assertFalse(result.loss_mask[0])
        self.assertEqual(result.frames_for("all"), (0,))

    def test_extremely_slowed_signal_expands_to_exact_frames(self):
        sample = Sample(8000, 800)  # 0.1 s
        result = project_sample(
            sample,
            AugmentPlan(
                seed=1, window_start_s=F(0), window_end_s=F(1, 10),
                segments=(StretchSegment(F(0), F(1, 10), F(1, 100)),),
            ),
            [Label("a", F(0), F(1, 100))],
            AlignmentRule(100),
        )
        self.assertEqual(result.num_frames, 1000)
        # 0.01 s of source at speed 1/100 becomes 1 s -> 100 frames
        self.assertEqual(result.frames_for("a"), tuple(range(0, 100)))
        self.assertEqual(result.loss_frame_count, 1000)

    def test_one_microsecond_residual_after_crop_survives_to_one_frame(self):
        # Label ends 1 us past the window start -> 1 us of retained signal.
        sample = Sample(16000, 48000)
        plan = AugmentPlan(seed=1, window_start_s=F(1), window_end_s=F(2))
        result = project_sample(
            sample, plan, [Label("sliver", F(1) - F(1, 2) + US / 2, F(1) + US)],
            AlignmentRule(100),
        )
        frame_label = result.labels[0]
        self.assertTrue(frame_label.clipped_head)
        self.assertFalse(frame_label.dropped)
        self.assertEqual(frame_label.augmented_start_s, F(0))
        self.assertEqual(frame_label.frames, (0,))

    def test_last_frame_boundary_label_is_exact(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
            [Label("end", F(99, 100), F(1))],
            AlignmentRule(100),
        )
        self.assertEqual(result.num_frames, 100)
        self.assertEqual(result.frames_for("end"), (99,))


class OddRateTest(unittest.TestCase):
    def test_44100_labels_project_on_a_100hz_grid(self):
        sample = Sample(44100, 44100, "odd")
        result = project_sample(
            sample,
            AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
            [Label.from_native_frames("a", sample, 4410, 8820)],
            AlignmentRule(100),
        )
        self.assertEqual(result.frames_for("a"), tuple(range(10, 20)))

    def test_native_grid_default_is_the_sample_rate(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
            [],
        )
        self.assertEqual(result.num_frames, 16000)
        self.assertEqual(result.alignment.frame_rate_hz, 16000)

    def test_44100_native_frame_label_on_native_grid(self):
        sample = Sample(44100, 44100)
        label = Label.from_native_frames("n", sample, 100, 200)
        result = project_sample(
            sample,
            AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
            [label],
        )
        self.assertEqual(result.frames_for("n"), tuple(range(100, 200)))

    def test_grid_finer_than_native_rate(self):
        sample = Sample(8000, 8000)
        result = project_sample(
            sample,
            AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
            [Label("a", F(1, 8), F(1, 4))],
            AlignmentRule(16000),
        )
        self.assertEqual(result.frames_for("a"), tuple(range(2000, 4000)))


class CenterPolicyCrossCheckTest(unittest.TestCase):
    def test_center_policy_matches_brute_force(self):
        sample = Sample(16000, 16000)
        alignment = AlignmentRule(100, edge_policy="center")
        plan = AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1))
        for k in range(0, 100):
            start = F(k, 100) + F(1, 200)
            for width in (US, F(1, 100), F(3, 200)):
                end = start + width
                if end > 1:
                    continue
                label = Label(k, start, end)
                result = project_sample(sample, plan, [label], alignment)
                self.assertEqual(
                    result.frames_for(k),
                    tuple(brute_force_frames(start, end, alignment, result.num_frames)),
                    msg=f"start={start} width={width}",
                )


class PlanEdgeTest(unittest.TestCase):
    def test_full_length_crop_at_the_sample_end(self):
        sample = Sample(16000, 16000)
        plan = make_plan(sample, seed=5, crop_duration_s=F(1))
        self.assertEqual(plan.window_start_s, 0)
        self.assertEqual(plan.window_end_s, 1)

    def test_crop_duration_flooring_is_deterministic(self):
        sample = Sample(16000, 16000)
        first = make_plan(sample, seed=5, crop_duration_s=F(1, 3))
        second = make_plan(sample, seed=5, crop_duration_s=F(1, 3))
        self.assertEqual(first, second)
        # 1/3 s floored to whole microseconds
        self.assertEqual(
            (first.window_end_s - first.window_start_s) * 10**6,
            333_333,
        )

    def test_segments_can_cover_the_whole_window(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            AugmentPlan(
                seed=1, window_start_s=F(0), window_end_s=F(1),
                segments=(StretchSegment(F(0), F(1), F(4)),),
            ),
            [],
            AlignmentRule(100),
        )
        self.assertEqual(result.num_frames, 25)
        self.assertEqual(result.loss_frame_count, 25)

    def test_zero_pad_and_zero_stretch_leaves_all_signal(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            make_plan(sample, seed=1),
            [],
            AlignmentRule(100),
        )
        self.assertEqual(result.padding_frame_count, 0)
        self.assertEqual(result.loss_frame_count, 100)


if __name__ == "__main__":
    unittest.main()
