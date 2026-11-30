"""Exact per-record probability and cross-derivation checks."""

from __future__ import annotations

import itertools
import unittest
from fractions import Fraction

from privacy_accounting import (
    STOP,
    MappingPrior,
    Protocol,
    ReportSpec,
    SamplingRule,
    visible_probability,
)
from privacy_accounting.accounting import record_symbols_probability, visible_records

from helpers import brute_force_record, full_budget, small_protocol


class HandComputedProbabilityTests(unittest.TestCase):
    def test_single_report_hand_derivation(self):
        # prior: direct 3/4, swapped 1/4; flip 1/10.
        # P(1 | first) = 3/4 * 1/10 + 1/4 * 9/10 = 3/40 + 9/40 = 12/40 = 3/10.
        # P(1 | second) = 3/4 * 9/10 + 1/4 * 1/10 = 27/40 + 1/40 = 7/10.
        protocol = small_protocol()
        self.assertEqual(visible_probability((1, STOP), False, protocol), Fraction(3, 10))
        self.assertEqual(visible_probability((1, STOP), True, protocol), Fraction(7, 10))

    def test_record_body_is_exact_under_hidden_mapping(self):
        # P(0, 0, 1 | first) = 3/4*(9/10)^2*(1/10) + 1/4*(1/10)^2*(9/10)
        #                      = 243/4000 + 9/4000 = 252/4000 = 63/1000.
        protocol = small_protocol()
        body = record_symbols_probability((0, 0, 1), 0, protocol.prior, protocol.flip)
        self.assertEqual(body, Fraction(63, 1000))

    def test_sampling_rule_scales_probability(self):
        # stop_on_one: the record (0, 1, STOP) continues after the 0 (p=1) and
        # stops after the 1 (p=1 - 0 = 1), so the rule contributes 1.
        protocol = small_protocol(rule=SamplingRule(Fraction(1), Fraction(0)))
        self.assertEqual(
            visible_probability((0, 1, STOP), False, protocol),
            record_symbols_probability((0, 1), 0, protocol.prior, protocol.flip),
        )

    def test_rule_forbidden_stop_has_probability_zero(self):
        # Always continue: no record of two reports can stop at the end.
        protocol = small_protocol(rule=full_budget())
        self.assertEqual(visible_probability((0, 1, STOP), False, protocol), Fraction(0))
        self.assertEqual(visible_probability((0, 1, STOP), True, protocol), Fraction(0))

    def test_ten_report_cap_forces_visible_stop(self):
        # With always-continue the cap ends the record, so a ten-report record is
        # reachable while a nine-report one is not.
        protocol = small_protocol(rule=full_budget())
        ten = (0,) * 10 + (STOP,)
        nine = (0,) * 9 + (STOP,)
        self.assertGreater(visible_probability(ten, False, protocol), 0)
        self.assertEqual(visible_probability(nine, False, protocol), Fraction(0))

    def test_probabilities_match_independent_enumeration(self):
        protocols = [
            Protocol(prior=MappingPrior(Fraction(3, 7)), flip=Fraction(2, 5),
                     rule=SamplingRule(Fraction(1, 5), Fraction(4, 5))),
            Protocol(prior=MappingPrior(Fraction(0)), flip=Fraction(1, 3),
                     rule=SamplingRule(Fraction(1), Fraction(1, 4))),
            Protocol(prior=MappingPrior(Fraction(1)), flip=Fraction(1, 2),
                     rule=full_budget()),
            Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(0),
                     rule=SamplingRule(Fraction(0), Fraction(1))),
        ]
        for protocol in protocols:
            for length in range(1, 6):
                for bits in itertools.product((0, 1), repeat=length):
                    record = bits + (STOP,)
                    for index in (0, 1):
                        value = protocol.hypotheses.value_at(index)
                        self.assertEqual(
                            visible_probability(record, value, protocol),
                            brute_force_record(record, index, protocol),
                            msg=f"{protocol} {record} {value}",
                        )


class CapTests(unittest.TestCase):
    def test_full_budget_mass_reaches_cap(self):
        # "Always continue" can only end at the ten-report cap; every shorter
        # record is dead, and the capped records carry the whole distribution.
        protocol = small_protocol(rule=full_budget())
        for length in range(1, 10):
            for bits in itertools.product((0, 1), repeat=length):
                self.assertEqual(
                    visible_probability(bits + (STOP,), False, protocol), Fraction(0)
                )
        library_total = sum(
            visible_probability(record, True, protocol)
            for record in visible_records(protocol)
        )
        self.assertEqual(library_total, Fraction(1))


class StructureTests(unittest.TestCase):
    def test_structural_errors_raise(self):
        protocol = small_protocol()
        for bad in [(), (0,), (STOP,), (0, STOP, 1), (2, STOP), (0, "STOP", STOP)]:
            with self.assertRaises(ValueError):
                visible_probability(bad, False, protocol)

    def test_report_spec_rejects_eleven_reports(self):
        with self.assertRaises(ValueError):
            ReportSpec.parse((0,) * 11 + (STOP,))
        ReportSpec.parse((0,) * 10 + (STOP,))

    def test_wrong_hypothesis_value_rejected(self):
        with self.assertRaises(ValueError):
            visible_probability((0, STOP), 2, small_protocol())


class NormalisationTests(unittest.TestCase):
    def test_short_records_match_independent_enumeration(self):
        # Compare the library total against the independent enumeration over all
        # records of up to four reports.  Both include the tail only implicitly,
        # so this checks agreement, not unit mass.
        protocol = Protocol(prior=MappingPrior(Fraction(2, 5)), flip=Fraction(1, 4),
                            rule=SamplingRule(Fraction(1, 3), Fraction(2, 3)))
        for index in (0, 1):
            for length in range(1, 5):
                for bits in itertools.product((0, 1), repeat=length):
                    record = bits + (STOP,)
                    value = protocol.hypotheses.value_at(index)
                    self.assertEqual(
                        visible_probability(record, value, protocol),
                        brute_force_record(record, index, protocol),
                    )

    def test_distribution_sums_to_one(self):
        # Deterministic or capped rules put no mass past the reachable lengths,
        # so summing every visible record must give exactly one.
        protocols = [
            small_protocol(),
            small_protocol(direct=Fraction(0), flip=Fraction(1, 3)),
            small_protocol(direct=Fraction(1), flip=Fraction(0)),
            Protocol(prior=MappingPrior(Fraction(2, 5)), flip=Fraction(1, 4),
                     rule=SamplingRule(Fraction(0), Fraction(0))),
        ]
        for protocol in protocols:
            for value in (False, True):
                library_total = sum(
                    visible_probability(record, value, protocol)
                    for record in visible_records(protocol)
                )
                self.assertEqual(library_total, Fraction(1), msg=str(protocol))


if __name__ == "__main__":
    unittest.main()
