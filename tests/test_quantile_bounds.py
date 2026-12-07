import unittest

from slo_judge import (
    EmptyPopulationError,
    InvalidInputError,
    RequestDomain,
    compute_quantile_bounds,
    order_statistic,
    quantile_rank,
)


def domain(request_id: str, low: int, high: int) -> RequestDomain:
    return RequestDomain.merge(request_id, [(low, high)])


def assert_assignment_feasible(
    testcase: unittest.TestCase, domains: list[RequestDomain], bounds
) -> None:
    domains_by_id = {domain.request_id: domain for domain in domains}
    for assignment in (bounds.earliest_assignment, bounds.latest_assignment):
        for request_id, bucket in assignment.entries:
            testcase.assertIn(request_id, domains_by_id)
            testcase.assertTrue(domains_by_id[request_id].allows(bucket))
        observed_rank_value = order_statistic(assignment.buckets.values(), assignment.rank)
        testcase.assertEqual(observed_rank_value, assignment.quantile_bucket)


class QuantileRankTests(unittest.TestCase):
    def test_nearest_rank_boundaries(self) -> None:
        self.assertEqual(quantile_rank(20, 0.95), 19)
        self.assertEqual(quantile_rank(12, 0.75), 9)
        self.assertEqual(quantile_rank(12, 0.9), 11)
        self.assertEqual(quantile_rank(10, 0.1), 1)
        self.assertEqual(quantile_rank(10, 0.0), 1)
        self.assertEqual(quantile_rank(10, 1.0), 10)
        self.assertEqual(quantile_rank(5, rank=3), 3)

    def test_invalid_rank_and_quantile(self) -> None:
        with self.assertRaises(EmptyPopulationError):
            quantile_rank(0, 0.95)
        with self.assertRaises(InvalidInputError):
            quantile_rank(5, rank=0)
        with self.assertRaises(InvalidInputError):
            quantile_rank(5, rank=6)
        with self.assertRaises(InvalidInputError):
            quantile_rank(5, 1.2)
        with self.assertRaises(InvalidInputError):
            quantile_rank(5, "not-a-number")


class QuantileBoundsTests(unittest.TestCase):
    def setUp(self) -> None:
        # Crossed/overlapping domains create the interleaving case.
        self._domains = [
            domain("wide-low", 0, 10),
            domain("narrow-middle", 2, 3),
            domain("middle-high", 5, 8),
        ]

    def test_crossed_endpoints_for_explicit_second_rank(self) -> None:
        bounds = compute_quantile_bounds(self._domains, rank=2)

        self.assertEqual((bounds.earliest_bucket, bounds.latest_bucket), (2, 8))
        self.assertEqual(
            bounds.earliest_assignment.buckets,
            {"wide-low": 0, "narrow-middle": 2, "middle-high": 5},
        )
        self.assertEqual(
            bounds.latest_assignment.buckets,
            {"wide-low": 10, "narrow-middle": 3, "middle-high": 8},
        )
        assert_assignment_feasible(self, self._domains, bounds)

        self.assertEqual(bounds.earliest_assignment.quantile_bucket, 2)
        self.assertEqual(bounds.latest_assignment.quantile_bucket, 8)

    def test_single_request_keeps_full_domain_as_bounds(self) -> None:
        bounds = compute_quantile_bounds([domain("only", 2, 7)], 0.95)
        self.assertEqual(bounds.rank, 1)
        self.assertEqual((bounds.earliest_bucket, bounds.latest_bucket), (2, 7))
        assert_assignment_feasible(self, [domain("only", 2, 7)], bounds)

    def test_p95_nearest_rank_uses_nineteenth_of_twenty(self) -> None:
        domains = [domain(f"r{i:02d}", i, i + 1 if i < 19 else 19) for i in range(20)]
        bounds = compute_quantile_bounds(domains, "0.95")
        self.assertEqual(bounds.rank, 19)
        # Sorted lower endpoints are 0..19; the 19th is index/bucket 18.
        self.assertEqual(bounds.earliest_bucket, 18)
        # Sorted upper endpoints: 1,2,...,19,19; the 19th is 19.
        self.assertEqual(bounds.latest_bucket, 19)
        assert_assignment_feasible(self, domains, bounds)

    def test_min_and_max_quantiles(self) -> None:
        domains = [domain("a", 1, 4), domain("b", 2, 5), domain("c", 0, 3)]
        minimum = compute_quantile_bounds(domains, 0.0)
        maximum = compute_quantile_bounds(domains, 1.0)
        self.assertEqual((minimum.earliest_bucket, minimum.latest_bucket), (0, 3))
        self.assertEqual((maximum.earliest_bucket, maximum.latest_bucket), (2, 5))
        assert_assignment_feasible(self, domains, minimum)
        assert_assignment_feasible(self, domains, maximum)

    def test_empty_and_duplicate_populations_are_rejected(self) -> None:
        with self.assertRaises(EmptyPopulationError):
            compute_quantile_bounds([], 0.95)
        duplicate = [domain("same", 0, 1), domain("same", 2, 3)]
        with self.assertRaises(InvalidInputError):
            compute_quantile_bounds(duplicate, 0.95)


if __name__ == "__main__":
    unittest.main()
