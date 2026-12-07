import unittest

from slo_judge import (
    InvalidInputError,
    RequestDomain,
    SLOVerdict,
    assess_domains,
    classify_bounds,
    compute_quantile_bounds,
)


def d(request_id: str, low: int, high: int) -> RequestDomain:
    return RequestDomain.merge(request_id, [(low, high)])


class SLOClassificationTests(unittest.TestCase):
    def test_guaranteed_meet_when_latest_quantile_within_limit(self) -> None:
        domains = [
            d("a", 0, 1),
            d("b", 1, 2),
            d("c", 2, 3),
            d("d", 0, 2),
            d("e", 1, 3),
        ]
        assessment = assess_domains(domains, max_allowed_bucket=3, quantile=0.6)
        # q=0.6, n=5 -> rank 3. Upper endpoints sorted [1, 2, 3, 2? Wait...]
        bounds = assessment.bounds
        self.assertEqual(bounds.rank, 3)
        self.assertLessEqual(bounds.latest_bucket, 3)
        self.assertEqual(assessment.verdict, SLOVerdict.GUARANTEED_MEET)
        self.assertTrue(assessment.earliest_meets_slo)
        self.assertTrue(assessment.latest_meets_slo)
        self.assertIn("一定达标", assessment.to_dict()["verdict_label"])

    def test_guaranteed_breach_when_earliest_quantile_above_limit(self) -> None:
        domains = [
            d("a", 4, 6),
            d("b", 5, 7),
            d("c", 6, 8),
            d("d", 7, 9),
            d("e", 8, 10),
        ]
        assessment = assess_domains(domains, max_allowed_bucket=3, quantile=0.6)
        self.assertEqual(assessment.bounds.rank, 3)
        # Third smallest lower endpoint is 6.
        self.assertEqual(assessment.bounds.earliest_bucket, 6)
        self.assertEqual(assessment.verdict, SLOVerdict.GUARANTEED_BREACH)
        self.assertFalse(assessment.earliest_meets_slo)
        self.assertFalse(assessment.latest_meets_slo)
        self.assertIn("一定超标", assessment.to_dict()["verdict_label"])

    def test_straddling_interval_is_insufficient_sampling(self) -> None:
        domains = [
            d("a", 0, 1),
            d("b", 0, 1),
            d("c", 0, 4),
            d("d", 0, 9),
            d("e", 0, 9),
        ]
        assessment = assess_domains(domains, max_allowed_bucket=3, quantile=0.6)
        bounds = assessment.bounds
        # Rank 3: lower third = 0; upper endpoints sorted [1, 1, 4, 9, 9].
        self.assertEqual((bounds.earliest_bucket, bounds.latest_bucket), (0, 4))
        self.assertEqual(assessment.verdict, SLOVerdict.INSUFFICIENT_SAMPLING)
        self.assertTrue(assessment.earliest_meets_slo)
        self.assertFalse(assessment.latest_meets_slo)
        self.assertEqual(
            assessment.to_dict()["verdict"], "insufficient_sampling"
        )

    def test_threshold_boundary_is_inclusive_and_asymmetric(self) -> None:
        domains = [d("forced-low", 0, 0), d("wide", 0, 5), d("high", 3, 5)]
        bounds = compute_quantile_bounds(domains, rank=2)
        # Second smallest lower endpoint is 0; second smallest upper is 5.
        self.assertEqual((bounds.earliest_bucket, bounds.latest_bucket), (0, 5))

        # Limit 0: even earliest b0 is allowed, but latest b5 is not.
        uncertain = classify_bounds(bounds, 0)
        self.assertEqual(uncertain.verdict, SLOVerdict.INSUFFICIENT_SAMPLING)

        # Limit 5: latest equals the maximum possible quantile bucket and passes.
        meet = classify_bounds(bounds, 5)
        self.assertEqual(meet.verdict, SLOVerdict.GUARANTEED_MEET)

        # Limit 4: earliest b0 passes but latest b5 fails.
        uncertain_at_four = classify_bounds(bounds, 4)
        self.assertEqual(
            uncertain_at_four.verdict, SLOVerdict.INSUFFICIENT_SAMPLING
        )

        # Limit -1 is invalid because bucket indices are non-negative.
        with self.assertRaises(InvalidInputError):
            classify_bounds(bounds, -1)

    def test_exact_earliest_at_limit_but_latest_above_is_uncertain(self) -> None:
        domains = [d("a", 3, 3), d("b", 0, 6)]
        bounds = compute_quantile_bounds(domains, rank=1)
        self.assertEqual((bounds.earliest_bucket, bounds.latest_bucket), (0, 3))
        # For rank 1 (minimum), earliest is min low=0 actually. Use rank 2 below.
        bounds_rank2 = compute_quantile_bounds(domains, rank=2)
        self.assertEqual((bounds_rank2.earliest_bucket, bounds_rank2.latest_bucket), (3, 6))
        assessment = classify_bounds(bounds_rank2, 3)
        self.assertEqual(assessment.verdict, SLOVerdict.INSUFFICIENT_SAMPLING)
        self.assertTrue(assessment.earliest_meets_slo)
        self.assertFalse(assessment.latest_meets_slo)


if __name__ == "__main__":
    unittest.main()
