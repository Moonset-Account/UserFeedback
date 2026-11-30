"""Cross-batch ledger: reset clears exactly one batch's remembered mapping."""

from __future__ import annotations

import unittest
from fractions import Fraction

from privacy_accounting import (
    MappingPrior,
    Protocol,
    Reset,
    Send,
    ledger_probability,
)

from helpers import full_budget, small_protocol


class LedgerTests(unittest.TestCase):
    def test_single_batch_matches_record_probability(self):
        # One batch, three sends and no reset: the ledger must equal the record
        # body probability for the same symbol triple.
        protocol = small_protocol(direct=Fraction(3, 4), flip=Fraction(1, 10))
        events = [Send("A", 0), Send("A", 1), Send("A", 0)]
        from privacy_accounting import record_symbols_probability
        for value in (False, True):
            self.assertEqual(
                ledger_probability(events, value, protocol),
                record_symbols_probability((0, 1, 0), value, protocol.prior, protocol.flip),
            )

    def test_reset_renews_the_mapping(self):
        # Flip 0, fair prior: without a reset the two sends share a mapping, so
        # (0, 1) is impossible.  With a reset in between they are independent and
        # (0, 1) has probability 1/2 * 1/2 = 1/4.
        protocol = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(0),
                            rule=full_budget())
        shared = [Send("A", 0), Send("A", 1)]
        split = [Send("A", 0), Reset("A"), Send("A", 1)]
        self.assertEqual(ledger_probability(shared, False, protocol), Fraction(0))
        self.assertEqual(ledger_probability(split, False, protocol), Fraction(1, 4))

    def test_reset_of_one_batch_leaves_another_batch_intact(self):
        # Reset A does not touch B: B's two sends still share one mapping.
        protocol = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(0),
                            rule=full_budget())
        events = [
            Send("A", 0), Reset("A"),
            Send("B", 0), Send("B", 1),
        ]
        # A: single send 0, P=1/2.  B: (0, 1) impossible -> total 0.
        self.assertEqual(ledger_probability(events, False, protocol), Fraction(0))
        events_ok = [
            Send("A", 0), Reset("A"),
            Send("B", 1), Send("B", 1),
        ]
        # Under value False: A shows 0 only under the direct mapping (1/2), and
        # B shows 1,1 only under the swapped mapping (1/2), so the product is
        # 1/4 and neither batch's mapping was renewed by the other's reset.
        self.assertEqual(ledger_probability(events_ok, False, protocol), Fraction(1, 4))
        # Under value True the roles swap: A shows 0 under the swapped mapping
        # (1/2) and B shows 1,1 under the direct mapping (1/2), again 1/4.
        self.assertEqual(ledger_probability(events_ok, True, protocol), Fraction(1, 4))

    def test_reset_only_clears_the_named_batch(self):
        # Reset for A must not clear B's mapping even when A had no sends.
        protocol = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(0),
                            rule=full_budget())
        events = [Send("B", 0), Reset("A"), Send("B", 1)]
        self.assertEqual(ledger_probability(events, False, protocol), Fraction(0))

    def test_multi_batch_matches_hand_product(self):
        # Independent batches multiply.  A fair prior, flip 0, two batches each
        # showing 0 for value False: each segment has probability 1/2.
        protocol = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(0),
                            rule=full_budget())
        events = [Send("A", 0), Send("B", 0), Send("A", 0)]
        self.assertEqual(ledger_probability(events, False, protocol), Fraction(1, 4))

    def test_initial_mapping_is_honoured(self):
        protocol = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(0),
                            rule=full_budget())
        # B starts already mapped directly, so B showing 0 under value False is
        # certain while A remains marginalised.
        events = [Send("A", 0), Send("B", 0)]
        value = ledger_probability(events, False, protocol, initial={"B": (0, 1)})
        self.assertEqual(value, Fraction(1, 2) * Fraction(1))

    def test_reset_validation(self):
        with self.assertRaises(ValueError):
            Reset("")
        with self.assertRaises(ValueError):
            Send("A", 2)
        with self.assertRaises(ValueError):
            Send("", 0)


if __name__ == "__main__":
    unittest.main()
