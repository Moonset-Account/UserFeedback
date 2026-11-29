"""Frame quantisation: boundary labels, masks, mixed sample rates."""

from __future__ import annotations

import unittest
from fractions import Fraction as F

from support import brute_force_frames

from label_projection import (
    AlignmentRule,
    AugmentPlan,
    InvalidPlanError,
    Label,
    Sample,
    StretchSegment,
    project_batch,
    project_sample,
)

US = F(1, 10**6)


def full_plan(seconds: int, **kwargs):
    base = dict(seed=5, window_start_s=F(0), window_end_s=F(seconds))
    base.update(kwargs)
    return AugmentPlan(**base)


class TinyLabelBoundaryTest(unittest.TestCase):
    """Labels whose endpoints sit exactly on frame edges of a 100 Hz grid."""

    def setUp(self):
        # 3 seconds so labels late in the timeline stay inside the sample.
        self.sample = Sample(16000, 48000)
        self.plan = full_plan(3)
        self.alignment = AlignmentRule(100)

    def test_one_microsecond_label_inside_a_frame_occupies_that_frame(self):
        label = Label("tiny", F(2123, 1000), F(2123, 1000) + US)
        result = project_sample(self.sample, self.plan, [label], self.alignment)
        self.assertEqual(result.frames_for("tiny"), (212,))

    def test_one_microsecond_label_straddling_a_frame_edge_occupies_both(self):
        edge = F(212, 100)
        label = Label("tiny", edge - US / 2, edge + US / 2)
        result = project_sample(self.sample, self.plan, [label], self.alignment)
        self.assertEqual(result.frames_for("tiny"), (211, 212))

    def test_label_starting_on_edge_does_not_touch_previous_frame(self):
        result = project_sample(
            self.sample, self.plan, [Label("e", F(212, 100), F(213, 100))],
            self.alignment,
        )
        self.assertEqual(result.frames_for("e"), (212,))

    def test_label_ending_on_edge_does_not_touch_next_frame(self):
        result = project_sample(
            self.sample, self.plan, [Label("e", F(211, 100), F(212, 100))],
            self.alignment,
        )
        self.assertEqual(result.frames_for("e"), (211,))

    def test_one_microsecond_label_sitting_exactly_a_frame_wide(self):
        start = F(212, 100)
        label = Label("full", start, start + F(1, 100))
        result = project_sample(self.sample, self.plan, [label], self.alignment)
        self.assertEqual(result.frames_for("full"), (212,))

    def test_center_policy_drops_sub_frame_label_when_center_misses(self):
        label = Label("tiny", F(2121, 1000), F(2121, 1000) + US)
        overlap = project_sample(
            self.sample, self.plan, [label], AlignmentRule(100, edge_policy="overlap")
        )
        centre = project_sample(
            self.sample, self.plan, [label], AlignmentRule(100, edge_policy="center")
        )
        self.assertEqual(overlap.frames_for("tiny"), (212,))
        self.assertEqual(centre.frames_for("tiny"), ())

    def test_center_policy_includes_frame_whose_center_is_inside(self):
        label = Label("mid", F(2125, 1000), F(2125, 1000) + US)
        result = project_sample(
            self.sample, self.plan, [label], AlignmentRule(100, edge_policy="center")
        )
        self.assertEqual(result.frames_for("mid"), (212,))

    def test_brute_force_agrees_on_boundary_intervals(self):
        sample = Sample(16000, 16000)
        alignment = AlignmentRule(100)
        plan = full_plan(1)
        checked = 0
        for k in range(0, 100):
            start = F(k, 100)
            for width in (US, F(1, 100), F(7, 100)):
                end = start + width
                if end > 1:
                    continue
                label = Label(k, start, end)
                result = project_sample(sample, plan, [label], alignment)
                self.assertEqual(
                    result.frames_for(k),
                    tuple(
                        brute_force_frames(
                            label.start_s, label.end_s, alignment, result.num_frames
                        )
                    ),
                    msg=f"start={start} width={width}",
                )
                checked += 1
        self.assertGreater(checked, 250)

    def test_short_label_at_the_very_edge_of_a_crop(self):
        # A 1 us label ending exactly where the crop starts: dropped, source kept.
        sample = Sample(16000, 48000)
        plan = AugmentPlan(seed=1, window_start_s=F(212, 100), window_end_s=F(3))
        result = project_sample(
            sample, plan, [Label("edge", F(212, 100) - US, F(212, 100))], self.alignment
        )
        frame_label = result.labels[0]
        self.assertTrue(frame_label.dropped)
        self.assertEqual(frame_label.source_end_s, F(212, 100))
        self.assertEqual(frame_label.frames, ())

    def test_short_label_exactly_at_crop_start_is_kept_in_frame_zero(self):
        sample = Sample(16000, 48000)
        plan = AugmentPlan(seed=1, window_start_s=F(212, 100), window_end_s=F(3))
        result = project_sample(
            sample, plan, [Label("edge", F(212, 100), F(212, 100) + US)], self.alignment
        )
        frame_label = result.labels[0]
        self.assertFalse(frame_label.dropped)
        self.assertFalse(frame_label.narrowed)
        self.assertEqual(frame_label.augmented_start_s, F(0))
        self.assertEqual(frame_label.frames, (0,))


class PaddingMaskTest(unittest.TestCase):
    def test_padding_around_both_sides_is_masked_separately_from_labels(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            full_plan(1, lead_pad_s=F(1, 10), tail_pad_s=F(1, 10)),
            [Label("a", F(0), F(1))],
            AlignmentRule(100),
        )
        self.assertEqual(result.num_frames, 120)
        self.assertEqual(result.padding_mask[:10], (True,) * 10)
        self.assertEqual(result.padding_mask[10:110], (False,) * 100)
        self.assertEqual(result.padding_mask[110:], (True,) * 10)
        self.assertEqual(result.regions[:10], ("lead_pad",) * 10)
        self.assertEqual(result.regions[10:110], ("signal",) * 100)
        self.assertEqual(result.regions[110:], ("tail_pad",) * 10)
        self.assertEqual(result.loss_frame_count, 100)
        self.assertEqual(result.labels[0].frames, tuple(range(10, 110)))

    def test_labels_never_cover_padding_frames(self):
        sample = Sample(16000, 48000)
        plan = AugmentPlan(
            seed=1,
            window_start_s=F(1),
            window_end_s=F(2),
            lead_pad_s=F(2, 10),
            tail_pad_s=F(1, 10),
        )
        label = Label("all", F(1), F(2))
        result = project_sample(sample, plan, [label], AlignmentRule(100))
        covered = set(result.frames_for("all"))
        padding = {i for i, p in enumerate(result.padding_mask) if p}
        self.assertTrue(padding)
        self.assertEqual(covered & padding, set())
        self.assertEqual(covered, set(range(20, 120)))

    def test_partial_frames_at_padding_boundary_are_not_loss(self):
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            full_plan(1, lead_pad_s=F(1, 200), tail_pad_s=F(1, 200)),
            [],
            AlignmentRule(100),
        )
        self.assertEqual(result.num_frames, 101)
        self.assertEqual(
            [i for i, p in enumerate(result.partial_mask) if p], [0, 100]
        )
        self.assertEqual(result.partial_frame_count, 2)
        self.assertEqual(result.loss_frame_count, 99)
        self.assertTrue(result.padding_mask[0] is False and result.padding_mask[100] is False)

    def test_pad_frames_carry_no_loss(self):
        # 0.5 s of signal with 1 s of padding on each side, 10 Hz grid.
        sample = Sample(16000, 16000)
        result = project_sample(
            sample,
            AugmentPlan(
                seed=1, window_start_s=F(0), window_end_s=F(1, 2),
                lead_pad_s=F(1), tail_pad_s=F(1),
            ),
            [],
            AlignmentRule(10, num_frames=30),
        )
        self.assertEqual(result.num_frames, 30)
        # signal spans [1.0, 1.5): frames 10..14 fully signal; frame 15 starts
        # exactly where the signal ends, so it is padding, not partial.
        self.assertEqual(result.loss_frame_count, 5)
        self.assertEqual(result.partial_frame_count, 0)
        for k in list(range(0, 10)) + list(range(15, 30)):
            self.assertTrue(result.padding_mask[k], msg=f"frame {k}")
            self.assertFalse(result.loss_mask[k], msg=f"frame {k}")

    def test_extra_grid_frames_beyond_output_are_padding(self):
        result = project_sample(
            Sample(16000, 16000), full_plan(1), [], AlignmentRule(100, num_frames=110)
        )
        self.assertEqual(result.padding_mask[100:], (True,) * 10)
        self.assertEqual(result.regions[100:], ("tail_pad",) * 10)

    def test_grid_origin_offsets_frame_edges(self):
        result = project_sample(
            Sample(16000, 16000), full_plan(1), [Label("a", F(0), F(1, 10))],
            AlignmentRule(100, grid_origin_s=F(5, 1000)),
        )
        self.assertEqual(result.num_frames, 100)
        self.assertEqual(result.frames_for("a"), tuple(range(0, 10)))

    def test_masks_partition_frames_exactly(self):
        sample = Sample(16000, 48000)
        result = project_sample(
            sample,
            AugmentPlan(
                seed=4,
                window_start_s=F(1, 2),
                window_end_s=F(3, 2),
                lead_pad_s=F(1, 100),
                tail_pad_s=F(3, 100),
                segments=(StretchSegment(F(1, 2), F(1), F(3, 2)),),
            ),
            [],
            AlignmentRule(100),
        )
        for k in range(result.num_frames):
            flags = sum(
                [result.padding_mask[k], result.loss_mask[k], result.partial_mask[k]]
            )
            self.assertEqual(flags, 1, msg=f"frame {k}")


class MixedRateBatchTest(unittest.TestCase):
    def test_each_sample_uses_its_own_time_base_before_unification(self):
        hi = Sample(48000, 48000, "hi")   # 1 s
        lo = Sample(8000, 8000, "lo")     # 1 s
        plans = [
            AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1)),
            AugmentPlan(seed=2, window_start_s=F(0), window_end_s=F(1)),
        ]
        labels_hi = [Label.from_native_frames("h", hi, 4800, 9600)]
        labels_lo = [Label.from_native_frames("l", lo, 800, 1600)]
        results = project_batch(
            [(hi, plans[0], labels_hi), (lo, plans[1], labels_lo)],
            AlignmentRule(100),
        )
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].frames_for("h"), tuple(range(10, 20)))
        self.assertEqual(results[1].frames_for("l"), tuple(range(10, 20)))

    def test_identical_geometry_in_seconds_yields_identical_frames(self):
        hi = Sample(44100, 44100, "hi")
        lo = Sample(16000, 16000, "lo")
        plan_hi = AugmentPlan(seed=9, window_start_s=F(1, 4), window_end_s=F(3, 4))
        plan_lo = AugmentPlan(seed=9, window_start_s=F(1, 4), window_end_s=F(3, 4))
        results = project_batch(
            [
                (hi, plan_hi, [Label("x", F(3, 10), F(7, 10))]),
                (lo, plan_lo, [Label("x", F(3, 10), F(7, 10))]),
            ],
            AlignmentRule(100),
        )
        self.assertEqual(results[0].frames_for("x"), results[1].frames_for("x"))
        self.assertEqual(results[0].padding_mask, results[1].padding_mask)
        self.assertEqual(results[0].partial_mask, results[1].partial_mask)

    def test_native_frame_labels_depend_on_the_owning_rate(self):
        hi = Sample(48000, 48000, "hi")
        lo = Sample(8000, 8000, "lo")
        # The same *index* range spans different durations at different rates.
        label_hi = Label.from_native_frames("shared", hi, 0, 4800)   # 0.1 s
        label_lo_idx = Label.from_native_frames("shared", lo, 0, 4800)  # 0.6 s
        r_hi = project_sample(hi, full_plan(1), [label_hi], AlignmentRule(100))
        r_lo = project_sample(lo, full_plan(1), [label_lo_idx], AlignmentRule(100))
        self.assertEqual(r_hi.frames_for("shared"), tuple(range(0, 10)))
        self.assertEqual(r_lo.frames_for("shared"), tuple(range(0, 60)))

    def test_out_of_range_native_label_is_rejected(self):
        lo = Sample(8000, 8000, "lo")
        with self.assertRaises(Exception):
            Label.from_native_frames("bad", lo, 0, 8001)

    def test_batch_rejects_a_plan_beyond_its_own_sample(self):
        hi = Sample(48000, 96000, "hi")   # 2 s
        lo = Sample(8000, 8000, "lo")     # 1 s
        plan = AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(3, 2))
        with self.assertRaises(InvalidPlanError):
            project_batch([(hi, plan, []), (lo, plan, [])], AlignmentRule(100))

    def test_batch_preserves_input_order_and_isolates_samples(self):
        a = Sample(48000, 48000, "a")
        b = Sample(44100, 44100, "b")
        c = Sample(8000, 8000, "c")
        items = [
            (a, AugmentPlan(seed=1, window_start_s=F(0), window_end_s=F(1, 2)),
             [Label("x", F(1, 10), F(2, 10))]),
            (b, AugmentPlan(seed=2, window_start_s=F(1, 4), window_end_s=F(3, 4)),
             [Label("y", F(3, 10), F(4, 10))]),
            (c, AugmentPlan(seed=3, window_start_s=F(0), window_end_s=F(1)),
             []),
        ]
        results = project_batch(items, AlignmentRule(100))
        self.assertEqual([r.sample.name for r in results], ["a", "b", "c"])
        self.assertEqual(results[0].frames_for("x"), tuple(range(10, 20)))
        self.assertEqual(results[1].frames_for("y"), tuple(range(5, 15)))
        self.assertEqual(results[2].labels, ())


class AlignmentValidationTest(unittest.TestCase):
    def test_num_frames_smaller_than_needed_is_rejected(self):
        with self.assertRaises(InvalidPlanError):
            project_sample(
                Sample(16000, 16000), full_plan(1), [],
                AlignmentRule(100, num_frames=50),
            )

    def test_origin_must_be_within_one_frame(self):
        with self.assertRaises(InvalidPlanError):
            AlignmentRule(100, grid_origin_s=F(1, 50))

    def test_unknown_edge_policy_rejected(self):
        with self.assertRaises(InvalidPlanError):
            AlignmentRule(100, edge_policy="nearest")

    def test_zero_frame_rate_rejected(self):
        with self.assertRaises(InvalidPlanError):
            AlignmentRule(0)


if __name__ == "__main__":
    unittest.main()
