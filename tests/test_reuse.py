"""Reused internal choice: analytic marginal versus hidden-state enumeration."""

from __future__ import annotations

import itertools
import unittest
from fractions import Fraction

from privacy_accounting import (
    MappingPrior,
    Protocol,
    enumerate_hidden_states,
    record_symbols_probability,
    reuse_three_check,
)

from helpers import small_protocol, stop_on_one


class ReuseTests(unittest.TestCase):
    def test_three_reuses_match_enumeration_everywhere(self):
        # The hidden state is (mapping, three flip coins) = 16 states per value.
        # Both derivations must agree for every symbol triple and both values.
        protocols = [
            Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(0)),
            Protocol(prior=MappingPrior(Fraction(1)), flip=Fraction(0)),
            Protocol(prior=MappingPrior(Fraction(0)), flip=Fraction(1, 4)),
            Protocol(prior=MappingPrior(Fraction(3, 7)), flip=Fraction(1, 4)),
            Protocol(prior=MappingPrior(Fraction(1, 3)), flip=Fraction(1, 2)),
        ]
        for protocol in protocols:
            for bits in itertools.product((0, 1), repeat=3):
                for value in (False, True):
                    result = reuse_three_check(bits, value, protocol)
                    self.assertTrue(result["consistent"], msg=f"{protocol} {bits} {value}")
                    self.assertEqual(result["analytic"], result["enumerated"])
                    self.assertEqual(result["states"], 16)

    def test_reuse_shows_correlation_not_independence(self):
        # A fair mapping prior with no flip: three identical 0s stay together
        # with probability 1/2, not (1/2)^3.  This is the point of the check.
        protocol = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(0))
        joint = record_symbols_probability((0, 0, 0), False, protocol.prior, protocol.flip)
        self.assertEqual(joint, Fraction(1, 2))
        self.assertNotEqual(joint, Fraction(1, 2) ** 3)
        check = reuse_three_check((0, 0, 0), False, protocol)
        self.assertEqual(check["enumerated"], Fraction(1, 2))

    def test_deterministic_direct_mapping(self):
        protocol = Protocol(prior=MappingPrior(Fraction(1)), flip=Fraction(0))
        self.assertEqual(reuse_three_check((0, 0, 0), False, protocol)["analytic"], Fraction(1))
        self.assertEqual(reuse_three_check((0, 0, 0), True, protocol)["analytic"], Fraction(0))

    def test_general_enumeration_agrees_for_other_lengths(self):
        protocol = small_protocol(direct=Fraction(2, 5), flip=Fraction(3, 10), rule=stop_on_one())
        for length in (1, 2, 4, 5):
            for bits in itertools.product((0, 1), repeat=length):
                for value in (False, True):
                    self.assertTrue(
                        enumerate_hidden_states(bits, value, protocol)["consistent"]
                    )

    def test_state_count_formula(self):
        protocol = small_protocol()
        for length in (1, 2, 3):
            self.assertEqual(
                enumerate_hidden_states((0,) * length, False, protocol)["states"],
                2 * 2 ** length,
            )


if __name__ == "__main__":
    unittest.main()
