import itertools
import random
import unittest

from slo_judge import RequestDomain, compute_quantile_bounds, order_statistic


class BruteForceBoundVerificationTests(unittest.TestCase):
    """Independently enumerate every bucket assignment for small populations."""

    def assert_bounds_match_exhaustive_assignments(
        self, domains: list[RequestDomain], rank: int
    ) -> None:
        bounds = compute_quantile_bounds(domains, rank=rank)
        domains_choices = [
            tuple(range(domain.low_bucket, domain.high_bucket + 1))
            for domain in domains
        ]

        possible_quantiles = [
            order_statistic(assignment, rank)
            for assignment in itertools.product(*domains_choices)
        ]

        self.assertEqual(bounds.earliest_bucket, min(possible_quantiles))
        self.assertEqual(bounds.latest_bucket, max(possible_quantiles))
        self.assertEqual(
            bounds.earliest_assignment.quantile_bucket,
            bounds.earliest_bucket,
        )
        self.assertEqual(
            bounds.latest_assignment.quantile_bucket,
            bounds.latest_bucket,
        )

        # Both reported witnesses must be members of the enumerated space.
        earliest_tuple = tuple(
            bounds.earliest_assignment.buckets[domain.request_id]
            for domain in domains
        )
        latest_tuple = tuple(
            bounds.latest_assignment.buckets[domain.request_id]
            for domain in domains
        )
        self.assertIn(earliest_tuple, itertools.product(*domains_choices))
        self.assertIn(latest_tuple, itertools.product(*domains_choices))

    def test_fixed_crossed_interleaving_domains(self) -> None:
        domains = [
            RequestDomain.merge("wide-a", [(0, 9)]),
            RequestDomain.merge("narrow-b", [(2, 3)]),
            RequestDomain.merge("overlap-c", [(1, 6)]),
            RequestDomain.merge("high-d", [(5, 8)]),
        ]
        for rank in range(1, len(domains) + 1):
            with self.subTest(rank=rank):
                self.assert_bounds_match_exhaustive_assignments(domains, rank)

    def test_seeded_random_small_domains(self) -> None:
        rng = random.Random(20261208)
        for case in range(40):
            n = rng.randint(1, 4)
            domains = []
            for index in range(n):
                low = rng.randint(0, 4)
                high = rng.randint(low, 4)
                domains.append(RequestDomain.merge(f"r{case}-{index}", [(low, high)]))
            for rank in range(1, n + 1):
                with self.subTest(case=case, n=n, rank=rank):
                    self.assert_bounds_match_exhaustive_assignments(domains, rank)


if __name__ == "__main__":
    unittest.main()
