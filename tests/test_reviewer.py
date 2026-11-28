"""Scenario tests for review_authentication and the bucket/skew time model."""

import unittest

from federated_time import (
    BoundaryKind,
    Interval,
    InvalidReason,
    Observation,
    ReviewResult,
    Segment,
    Verdict,
    bucket_allowed_interval,
    review_authentication,
    skew_to_deciseconds,
)


def _window(seg: Segment) -> Interval:
    return seg.window()


class TestBucketModel(unittest.TestCase):
    def test_bucket_allowed_interval_zero_skew(self) -> None:
        # Bucket 20 with no skew: real time in [200, 210) ds.
        self.assertEqual(
            bucket_allowed_interval(20, 0),
            Interval(200, 210, True, False),
        )

    def test_bucket_allowed_interval_with_skew(self) -> None:
        # 0.5 s skew widens the allowed real interval by 5 ds on each side.
        self.assertEqual(
            bucket_allowed_interval(20, 5),
            Interval(195, 215, True, False),
        )

    def test_skew_quantisation_half_up_never_shrinks(self) -> None:
        self.assertEqual(skew_to_deciseconds(0.0), 0)
        self.assertEqual(skew_to_deciseconds(0.5), 5)
        self.assertEqual(skew_to_deciseconds(1.0), 10)
        # 0.06 s -> 0.6 ds, half-up rounds to 1 ds (conservative).
        self.assertEqual(skew_to_deciseconds(0.06), 1)
        # 0.04 s -> 0.4 ds, half-up rounds to 0 ds.
        self.assertEqual(skew_to_deciseconds(0.04), 0)

    def test_negative_skew_rejected(self) -> None:
        with self.assertRaises(ValueError):
            skew_to_deciseconds(-0.1)
        with self.assertRaises(ValueError):
            bucket_allowed_interval(0, -1)


class TestExactExpirySecond(unittest.TestCase):
    """Readings whose whole bucket starts exactly on the expiry second."""

    def test_exclusive_upper_boundary_is_certainly_invalid(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=20, label="at-expiry")
        result = review_authentication([seg], [obs], skew_seconds=0.0)

        self.assertIsInstance(result, ReviewResult)
        self.assertEqual(result.verdict, Verdict.CERTAIN_INVALID)
        review = result.observation_reviews[0]
        self.assertEqual(review.invalid_reason, InvalidReason.AFTER_NOT_AFTER)
        self.assertIsNone(review.credible_interval)
        self.assertEqual(review.allowed_interval, Interval(200, 210, True, False))
        self.assertEqual(result.credible_intervals, {})
        self.assertEqual(result.boundary_sources, ())

    def test_inclusive_upper_boundary_keeps_the_single_expiry_point(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=True)
        obs = Observation("s1", bucket_second=20, label="at-expiry")
        result = review_authentication([seg], [obs], skew_seconds=0.0)

        # Only the exact instant T = 20.0 s is admissible: still pending.
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        review = result.observation_reviews[0]
        self.assertEqual(review.credible_interval, Interval(200, 200, True, True))
        self.assertEqual(len(review.boundary_sources), 1)
        source = review.boundary_sources[0]
        self.assertEqual(source.kind, BoundaryKind.NOT_AFTER)
        self.assertEqual(source.boundary_ds, 200)
        self.assertTrue(source.boundary_inclusive)
        self.assertEqual(source.allowed_lo_ds, 200)
        self.assertEqual(source.allowed_hi_ds, 210)
        self.assertEqual(source.bucket_second, 20)
        self.assertEqual(source.skew_ds, 0)
        self.assertEqual(result.credible_intervals["s1"], (Interval(200, 200, True, True),))

    def test_exclusive_boundary_with_skew_becomes_boundary_pending(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=20, label="at-expiry-skew")
        result = review_authentication([seg], [obs], skew_seconds=0.5)
        # Allowed [19.5, 21.5) geometrically crosses the excluded expiry point:
        # instants below 20.0 s are valid, at/above it are not -> pending.
        review = result.observation_reviews[0]
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        self.assertEqual(review.credible_interval, Interval(195, 200, True, False))
        self.assertEqual(len(review.boundary_sources), 1)
        self.assertEqual(review.boundary_sources[0].kind, BoundaryKind.NOT_AFTER)
        self.assertFalse(review.boundary_sources[0].boundary_inclusive)

    def test_exclusive_boundary_large_skew_on_early_bucket_still_invalid(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        # Bucket 21 with 0.5 s skew -> [20.5, 22.5): entirely past the expiry.
        obs = Observation("s1", bucket_second=21, label="past-expiry-skew")
        result = review_authentication([seg], [obs], skew_seconds=0.5)
        self.assertEqual(result.verdict, Verdict.CERTAIN_INVALID)
        self.assertEqual(
            result.observation_reviews[0].invalid_reason,
            InvalidReason.AFTER_NOT_AFTER,
        )


class TestInsideBucketReadings(unittest.TestCase):
    """Readings whose whole bucket sits inside or straddles a window."""

    def test_bucket_fully_inside_window_is_certainly_valid(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=15, label="inside")
        result = review_authentication([seg], [obs], skew_seconds=0.0)

        self.assertEqual(result.verdict, Verdict.CERTAIN_VALID)
        review = result.observation_reviews[0]
        # Credible interval equals the whole allowed interval: [150, 160).
        self.assertEqual(review.credible_interval, Interval(150, 160, True, False))
        self.assertEqual(review.allowed_interval, review.credible_interval)
        self.assertEqual(review.boundary_sources, ())
        self.assertEqual(result.boundary_sources, ())

    def test_bucket_ending_on_inclusive_not_before_is_certainly_invalid(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=9, label="ends-at-start")
        result = review_authentication([seg], [obs], skew_seconds=0.0)

        # Bucket [9,10) never reaches the inclusive T=10.0 s boundary point.
        self.assertEqual(result.verdict, Verdict.CERTAIN_INVALID)
        review = result.observation_reviews[0]
        self.assertEqual(review.invalid_reason, InvalidReason.BEFORE_NOT_BEFORE)
        self.assertIsNone(review.credible_interval)
        self.assertEqual(review.boundary_sources, ())

    def test_bucket_ending_on_exclusive_not_after_is_certainly_valid(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=19, label="ends-at-expiry")
        result = review_authentication([seg], [obs], skew_seconds=0.0)

        # Bucket [19,20) lies wholly below the excluded expiry point T=20.0 s.
        self.assertEqual(result.verdict, Verdict.CERTAIN_VALID)
        review = result.observation_reviews[0]
        self.assertEqual(review.credible_interval, Interval(190, 200, True, False))
        self.assertEqual(review.boundary_sources, ())

    def test_bucket_ending_on_inclusive_not_after_is_certainly_valid(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=True)
        obs = Observation("s1", bucket_second=19, label="ends-at-closed-expiry")
        result = review_authentication([seg], [obs], skew_seconds=0.0)

        # Every instant of [19,20) is inside the closed window [10,20].
        self.assertEqual(result.verdict, Verdict.CERTAIN_VALID)
        review = result.observation_reviews[0]
        self.assertEqual(review.credible_interval, Interval(190, 200, True, False))
        self.assertEqual(review.boundary_sources, ())

    def test_skew_makes_bucket_straddle_not_before(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=9, label="skew-straddle-start")
        result = review_authentication([seg], [obs], skew_seconds=0.5)

        # Allowed [8.5,10.5) crosses the not-before boundary at 10.0 s.
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        review = result.observation_reviews[0]
        self.assertEqual(review.credible_interval, Interval(100, 105, True, False))
        self.assertEqual(len(review.boundary_sources), 1)
        source = review.boundary_sources[0]
        self.assertEqual(source.kind, BoundaryKind.NOT_BEFORE)
        self.assertEqual(source.boundary_ds, 100)
        self.assertTrue(source.boundary_inclusive)
        self.assertEqual(source.skew_ds, 5)

    def test_skew_makes_bucket_straddle_exclusive_not_after(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=19, label="skew-straddle-end")
        result = review_authentication([seg], [obs], skew_seconds=0.5)

        # Allowed [18.5,20.5) crosses the excluded expiry at 20.0 s; the
        # credible part is [18.5,20.0).
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        review = result.observation_reviews[0]
        self.assertEqual(review.credible_interval, Interval(185, 200, True, False))
        source = review.boundary_sources[0]
        self.assertEqual(source.kind, BoundaryKind.NOT_AFTER)
        self.assertFalse(source.boundary_inclusive)
        self.assertEqual(source.allowed_lo_ds, 185)
        self.assertEqual(source.allowed_hi_ds, 205)

    def test_skew_makes_bucket_straddle_inclusive_not_after(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=True)
        obs = Observation("s1", bucket_second=19, label="skew-straddle-closed-end")
        result = review_authentication([seg], [obs], skew_seconds=0.5)

        # Window [10,20]; allowed [18.5,20.5); credible [18.5,20.0].
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        review = result.observation_reviews[0]
        self.assertEqual(review.credible_interval, Interval(185, 200, True, True))
        source = review.boundary_sources[0]
        self.assertEqual(source.kind, BoundaryKind.NOT_AFTER)
        self.assertTrue(source.boundary_inclusive)

    def test_bucket_strictly_before_window_is_certainly_invalid(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=5, label="early")
        result = review_authentication([seg], [obs], skew_seconds=0.0)

        self.assertEqual(result.verdict, Verdict.CERTAIN_INVALID)
        review = result.observation_reviews[0]
        self.assertEqual(review.invalid_reason, InvalidReason.BEFORE_NOT_BEFORE)
        self.assertIsNone(review.credible_interval)

    def test_bucket_touching_not_before_from_below_becomes_pending_with_skew(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=9, label="touch-start")
        result = review_authentication([seg], [obs], skew_seconds=0.5)
        # With skew 0.5 s: allowed [8.5, 10.5) intersects [10, 20) -> [10, 10.5).
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        self.assertEqual(
            result.observation_reviews[0].credible_interval,
            Interval(100, 105, True, False),
        )


class TestClockSkew(unittest.TestCase):
    def test_skew_turns_certain_valid_into_pending_at_expiry_side(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        # Bucket 19 with no skew is pending already; use bucket 18 with skew
        # so the widened allowed interval crosses the expiry boundary.
        obs = Observation("s1", bucket_second=18, label="skew-cross-end")
        no_skew = review_authentication([seg], [obs], skew_seconds=0.0)
        self.assertEqual(no_skew.verdict, Verdict.CERTAIN_VALID)

        with_skew = review_authentication([seg], [obs], skew_seconds=1.5)
        # Allowed [180-15, 190+15) = [165, 205); credible [165, 200).
        self.assertEqual(with_skew.verdict, Verdict.BOUNDARY_PENDING)
        review = with_skew.observation_reviews[0]
        self.assertEqual(review.allowed_interval, Interval(165, 205, True, False))
        self.assertEqual(review.credible_interval, Interval(165, 200, True, False))
        self.assertEqual(review.boundary_sources[0].kind, BoundaryKind.NOT_AFTER)
        self.assertEqual(review.boundary_sources[0].skew_ds, 15)

    def test_skew_turns_certain_valid_into_pending_at_start_side(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=11, label="skew-cross-start")
        self.assertEqual(
            review_authentication([seg], [obs], 0.0).verdict,
            Verdict.CERTAIN_VALID,
        )
        result = review_authentication([seg], [obs], skew_seconds=1.5)
        # Allowed [110-15, 120+15) = [95, 135); credible [100, 135).
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        review = result.observation_reviews[0]
        self.assertEqual(review.credible_interval, Interval(100, 135, True, False))
        self.assertEqual(review.boundary_sources[0].kind, BoundaryKind.NOT_BEFORE)

    def test_interior_bucket_remains_valid_with_large_skew(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=300, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=15, label="deep-inside")
        result = review_authentication([seg], [obs], skew_seconds=2.0)
        # Allowed [130, 180) fully inside [100, 300).
        self.assertEqual(result.verdict, Verdict.CERTAIN_VALID)
        self.assertEqual(
            result.observation_reviews[0].credible_interval,
            Interval(130, 180, True, False),
        )

    def test_skew_makes_early_bucket_pending(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=9, label="skew-early")
        result = review_authentication([seg], [obs], skew_seconds=0.5)
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        review = result.observation_reviews[0]
        self.assertEqual(review.allowed_interval, Interval(85, 105, True, False))
        self.assertEqual(review.credible_interval, Interval(100, 105, True, False))

    def test_skew_keeps_far_bucket_certainly_invalid(self) -> None:
        seg = Segment("s1", not_before_ds=100, not_after_ds=200, not_after_inclusive=False)
        obs = Observation("s1", bucket_second=21, label="skew-late")
        result = review_authentication([seg], [obs], skew_seconds=0.5)
        # Allowed [205, 220) never reaches 200.
        self.assertEqual(result.verdict, Verdict.CERTAIN_INVALID)
        self.assertEqual(
            result.observation_reviews[0].invalid_reason,
            InvalidReason.AFTER_NOT_AFTER,
        )


class TestRenewalSegments(unittest.TestCase):
    """Renewal coverage only applies inside its declared session segment."""

    def _segments(self) -> list[Segment]:
        # Original credential covers segment A: [10.0s, 20.0s)
        # Renewal covers segment B: [25.0s, 30.0s) with a declared gap.
        return [
            Segment("A", 100, 200, not_after_inclusive=False),
            Segment("B", 250, 300, not_after_inclusive=True),
        ]

    def test_observation_in_gap_cannot_borrow_renewal_time(self) -> None:
        segments = self._segments()
        obs = Observation("A", bucket_second=24, label="gap-bound-to-A")
        result = review_authentication(segments, [obs], skew_seconds=0.0)
        self.assertEqual(result.verdict, Verdict.CERTAIN_INVALID)
        self.assertEqual(
            result.observation_reviews[0].invalid_reason,
            InvalidReason.AFTER_NOT_AFTER,
        )

    def test_observation_inside_renewal_segment_uses_its_own_window(self) -> None:
        segments = self._segments()
        obs = Observation("B", bucket_second=27, label="renewal-inside")
        result = review_authentication(segments, [obs], skew_seconds=0.0)
        self.assertEqual(result.verdict, Verdict.CERTAIN_VALID)
        self.assertEqual(
            result.observation_reviews[0].credible_interval,
            Interval(270, 280, True, False),
        )

    def test_observation_on_renewal_expiry_respects_inclusive_agreement(self) -> None:
        segments = self._segments()
        obs = Observation("B", bucket_second=30, label="renewal-expiry")
        result = review_authentication(segments, [obs], skew_seconds=0.0)
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        self.assertEqual(
            result.observation_reviews[0].credible_interval,
            Interval(300, 300, True, True),
        )

    def test_old_credential_not_extended_into_next_segment(self) -> None:
        segments = self._segments()
        # Same reading bound to A is invalid even though B is valid later.
        bound_a = review_authentication(
            segments, [Observation("A", 26, label="x")], 0.0
        )
        bound_b = review_authentication(
            segments, [Observation("B", 26, label="x")], 0.0
        )
        self.assertEqual(bound_a.verdict, Verdict.CERTAIN_INVALID)
        self.assertEqual(bound_b.verdict, Verdict.CERTAIN_VALID)

    def test_credible_intervals_grouped_per_segment_never_merged(self) -> None:
        segments = self._segments()
        observations = [
            Observation("A", 15, label="a1"),
            Observation("B", 27, label="b1"),
        ]
        result = review_authentication(segments, observations, 0.0)
        self.assertEqual(result.verdict, Verdict.CERTAIN_VALID)
        self.assertEqual(set(result.credible_intervals), {"A", "B"})
        self.assertEqual(
            result.credible_intervals["A"], (Interval(150, 160, True, False),)
        )
        self.assertEqual(
            result.credible_intervals["B"], (Interval(270, 280, True, False),)
        )


class TestAggregation(unittest.TestCase):
    def setUp(self) -> None:
        self.seg = Segment("s1", 100, 300, not_after_inclusive=False)

    def test_all_valid_aggregates_to_certain_valid(self) -> None:
        obs = [Observation("s1", 12, "o1"), Observation("s1", 25, "o2")]
        result = review_authentication([self.seg], obs, 0.0)
        self.assertEqual(result.verdict, Verdict.CERTAIN_VALID)
        self.assertEqual(len(result.observation_reviews), 2)

    def test_all_invalid_aggregates_to_certain_invalid(self) -> None:
        obs = [Observation("s1", 5, "o1"), Observation("s1", 35, "o2")]
        result = review_authentication([self.seg], obs, 0.0)
        self.assertEqual(result.verdict, Verdict.CERTAIN_INVALID)
        reasons = {r.invalid_reason for r in result.observation_reviews}
        self.assertEqual(
            reasons, {InvalidReason.BEFORE_NOT_BEFORE, InvalidReason.AFTER_NOT_AFTER}
        )

    def test_mixed_verdicts_aggregate_to_boundary_pending(self) -> None:
        obs = [Observation("s1", 15, "valid"), Observation("s1", 35, "invalid")]
        result = review_authentication([self.seg], obs, 0.0)
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)

    def test_valid_plus_pending_aggregates_to_boundary_pending(self) -> None:
        # Skew pushes the second bucket across the excluded expiry boundary.
        obs = [Observation("s1", 15, "valid"), Observation("s1", 29, "pending")]
        result = review_authentication([self.seg], obs, 0.5)
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        self.assertEqual(len(result.boundary_sources), 1)
        self.assertEqual(result.boundary_sources[0].kind, BoundaryKind.NOT_AFTER)

    def test_skew_crossing_not_before_reports_its_source(self) -> None:
        seg = Segment("s1", 100, 200, not_after_inclusive=False)
        # Skew 1.5 s widens bucket 10 ([10,11) s) to [8.5, 12.5) s, which
        # crosses the inclusive not-before boundary at 10.0 s.
        obs = Observation("s1", 10, label="wide")
        result = review_authentication([seg], [obs], skew_seconds=1.5)
        review = result.observation_reviews[0]
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        kinds = {s.kind for s in review.boundary_sources}
        self.assertEqual(kinds, {BoundaryKind.NOT_BEFORE})
        self.assertEqual(review.credible_interval, Interval(100, 125, True, False))

    def test_one_observation_straddling_both_boundaries_reports_two_sources(self) -> None:
        # A narrow 2.0 s window [15.0 s, 17.0 s) and a 3 s skew make the
        # allowed interval of bucket 16 cover both credential boundaries.
        seg = Segment("s1", 150, 170, not_after_inclusive=False)
        obs = Observation("s1", 16, label="covers-both")
        result = review_authentication([seg], [obs], skew_seconds=3.0)
        review = result.observation_reviews[0]
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        self.assertEqual(review.allowed_interval, Interval(130, 200, True, False))
        self.assertEqual(review.credible_interval, Interval(150, 170, True, False))
        self.assertEqual(
            [s.kind for s in review.boundary_sources],
            [BoundaryKind.NOT_BEFORE, BoundaryKind.NOT_AFTER],
        )
        self.assertEqual(len(result.boundary_sources), 2)

    def test_boundary_sources_aggregated_flat_in_result(self) -> None:
        seg = Segment("s1", 100, 200, not_after_inclusive=False)
        # With 0.5 s skew both boundary-adjacent buckets straddle a boundary.
        obs = [
            Observation("s1", 9, "p1"),
            Observation("s1", 19, "p2"),
        ]
        result = review_authentication([seg], obs, 0.5)
        self.assertEqual(result.verdict, Verdict.BOUNDARY_PENDING)
        self.assertEqual(len(result.boundary_sources), 2)
        self.assertEqual(
            [s.kind for s in result.boundary_sources],
            [BoundaryKind.NOT_BEFORE, BoundaryKind.NOT_AFTER],
        )
        self.assertEqual(
            [s.observation_label for s in result.boundary_sources], ["p1", "p2"]
        )


class TestEdgeCasesAndValidation(unittest.TestCase):
    def test_zero_length_exclusive_window_is_empty_and_invalid(self) -> None:
        seg = Segment("s1", 200, 200, not_after_inclusive=False)
        result = review_authentication([seg], [Observation("s1", 20, "x")], 0.0)
        self.assertEqual(result.verdict, Verdict.CERTAIN_INVALID)
        self.assertEqual(
            result.observation_reviews[0].invalid_reason,
            InvalidReason.EMPTY_WINDOW,
        )

    def test_zero_length_inclusive_window_admits_exact_point(self) -> None:
        seg = Segment("s1", 200, 200, not_after_inclusive=True)
        # Bucket 19 = [19,20) never contains T=20.0 -> invalid.
        r1 = review_authentication([seg], [Observation("s1", 19, "x")], 0.0)
        self.assertEqual(r1.verdict, Verdict.CERTAIN_INVALID)
        # Bucket 20 = [20,21) contains only the single point T=20.0 -> pending.
        r2 = review_authentication([seg], [Observation("s1", 20, "x")], 0.0)
        self.assertEqual(r2.verdict, Verdict.BOUNDARY_PENDING)
        self.assertEqual(
            r2.observation_reviews[0].credible_interval,
            Interval(200, 200, True, True),
        )

    def test_unknown_segment_reference_rejected(self) -> None:
        seg = Segment("s1", 100, 200, not_after_inclusive=False)
        with self.assertRaises(ValueError):
            review_authentication([seg], [Observation("ghost", 15, "x")], 0.0)

    def test_duplicate_segment_ids_rejected(self) -> None:
        segs = [
            Segment("s1", 100, 200, False),
            Segment("s1", 250, 300, False),
        ]
        with self.assertRaises(ValueError):
            review_authentication(segs, [Observation("s1", 15, "x")], 0.0)

    def test_empty_inputs_rejected(self) -> None:
        seg = Segment("s1", 100, 200, False)
        with self.assertRaises(ValueError):
            review_authentication([], [Observation("s1", 15, "x")], 0.0)
        with self.assertRaises(ValueError):
            review_authentication([seg], [], 0.0)

    def test_negative_skew_input_rejected(self) -> None:
        seg = Segment("s1", 100, 200, False)
        with self.assertRaises(ValueError):
            review_authentication([seg], [Observation("s1", 15, "x")], -0.1)

    def test_negative_bucket_second_supported(self) -> None:
        # Epoch-relative times may legitimately be negative in synthetic data.
        seg = Segment("s1", -50, 50, not_after_inclusive=False)
        result = review_authentication([seg], [Observation("s1", 0, "origin")], 0.0)
        self.assertEqual(result.verdict, Verdict.CERTAIN_VALID)
        self.assertEqual(
            result.observation_reviews[0].allowed_interval,
            Interval(0, 10, True, False),
        )


if __name__ == "__main__":
    unittest.main()
