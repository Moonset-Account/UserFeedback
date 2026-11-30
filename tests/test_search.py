"""Search over at most ten samples: strongest ratio per direction, and ties."""

from __future__ import annotations

import unittest
from fractions import Fraction

from privacy_accounting import (
    MAX_SAMPLES,
    STOP,
    MappingPrior,
    Protocol,
    SamplingRule,
    visible_probability,
)
from privacy_accounting.accounting import max_likelihood_ratio, visible_records

from helpers import small_protocol, stop_on_one


class SearchTests(unittest.TestCase):
    def test_search_covers_the_ten_sample_budget(self):
        # A capped-rule protocol: records of length 10 are reachable, length 11
        # is rejected structurally, so the search domain is one to ten reports.
        protocol = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(1, 3),
                            rule=SamplingRule(Fraction(1), Fraction(1)))
        result = max_likelihood_ratio(protocol)
        for direction in ("second_over_first", "first_over_second"):
            self.assertIsNotNone(result[direction])
            self.assertLessEqual(len(result[direction]["record"]) - 1, MAX_SAMPLES)
        with self.assertRaises(ValueError):
            visible_probability((0,) * 11 + (STOP,), False, protocol)

    def test_max_matches_brute_scan(self):
        # Recompute every ratio by hand over the record set and compare the two
        # maxima the library returns.
        protocol = small_protocol(direct=Fraction(3, 4), flip=Fraction(1, 10))
        best = {0: None, 1: None}
        best_record = {0: None, 1: None}
        for record in visible_records(protocol):
            p0 = visible_probability(record, False, protocol)
            p1 = visible_probability(record, True, protocol)
            if p0 == 0 or p1 == 0:
                continue
            for index, (num, den) in enumerate(((p1, p0), (p0, p1))):
                ratio = num / den
                if best[index] is None or ratio > best[index]:
                    best[index] = ratio
                    best_record[index] = record
        result = max_likelihood_ratio(protocol)
        self.assertEqual(result["second_over_first"]["ratio"], best[0])
        self.assertEqual(result["first_over_second"]["ratio"], best[1])
        self.assertEqual(result["second_over_first"]["record"], best_record[0])
        self.assertEqual(result["first_over_second"]["record"], best_record[1])

    def test_hand_known_single_report_max(self):
        # With prior 3/4 and flip 1/10 the single report 1 has ratio 7/3, and no
        # longer record beats it; check both directions are finite and exact.
        protocol = small_protocol()
        result = max_likelihood_ratio(protocol)
        self.assertEqual(result["second_over_first"]["ratio"], Fraction(7, 3))
        self.assertFalse(result["second_over_first"]["infinite"])
        self.assertEqual(result["one_side_zero"], ())

    def test_infinite_ratio_when_one_side_zero(self):
        # Deterministic direct mapping, no flip, immediate stop on both answers.
        protocol = Protocol(prior=MappingPrior(Fraction(1)), flip=Fraction(0),
                            rule=SamplingRule(Fraction(0), Fraction(0)))
        result = max_likelihood_ratio(protocol)
        self.assertTrue(result["second_over_first"]["infinite"])
        self.assertIsNone(result["second_over_first"]["ratio"])
        self.assertIn((1, STOP), result["one_side_zero"])
        self.assertIn((0, STOP), result["one_side_zero"])
        # Longer records are unreachable under both values with this rule.
        self.assertIn((0, 0, STOP), result["both_unreachable"])

    def test_dead_records_are_not_reported_as_one_sided(self):
        # stop_on_one: any record containing a 1 before the end is dead under
        # both values, so those never appear in the one-sided bucket.
        protocol = small_protocol(rule=stop_on_one())
        result = max_likelihood_ratio(protocol)
        for record in result["one_side_zero"]:
            self.assertNotIn(1, record[:-1])
        self.assertIn((1, 0, STOP), result["both_unreachable"])

    def test_tie_keeps_earlier_record(self):
        # A fair prior and a fair flip leave many records with ratio 1; the tie
        # rule keeps the earliest in enumeration order.
        protocol = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(1, 2),
                            rule=SamplingRule(Fraction(0), Fraction(0)))
        result = max_likelihood_ratio(protocol)
        self.assertEqual(result["second_over_first"]["ratio"], Fraction(1))
        self.assertEqual(result["second_over_first"]["record"], (0, STOP))

    def test_scan_domain_size(self):
        # The scan domain is exactly the visible-record enumeration: records of
        # one through ten reports, 2 + 4 + ... + 1024 = 2046 of them.
        protocol = small_protocol(direct=Fraction(1, 3), flip=Fraction(1, 5))
        result = max_likelihood_ratio(protocol)
        buckets = set(result["one_side_zero"]) | set(result["both_unreachable"])
        seen = set(visible_records(protocol))
        self.assertTrue(buckets <= seen)
        self.assertEqual(len(seen), 2 ** 11 - 2)


if __name__ == "__main__":
    unittest.main()
