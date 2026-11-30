"""Shared builders for the accounting tests.

Every protocol used here is small enough that its probability can be derived by
hand; the tests state the hand derivation in a comment next to the assertion.
"""

from __future__ import annotations

import itertools
from fractions import Fraction

from privacy_accounting import (
    MAPPINGS,
    STOP,
    MappingPrior,
    Protocol,
    SamplingRule,
)


def full_budget() -> SamplingRule:
    """Continue after either answer; only the ten-report cap stops reporting."""
    return SamplingRule(Fraction(1), Fraction(1))


def stop_on_one() -> SamplingRule:
    """Default rule: keep polling on 0, stop on 1."""
    return SamplingRule(Fraction(1), Fraction(0))


def stop_on_zero() -> SamplingRule:
    """Mirror rule: keep polling on 1, stop on 0."""
    return SamplingRule(Fraction(0), Fraction(1))


def brute_force_record(record, value_index, protocol):
    """Independent reference: enumerate hidden mapping plus every flip coin.

    Deliberately written without reusing the library's marginalisation so the
    tests compare two derivations rather than one implementation with itself.
    """
    flip = protocol.flip
    rule = protocol.rule
    symbols = list(record)
    assert symbols[-1] == STOP
    symbols = symbols[:-1]
    total = Fraction(0)
    for mapping in MAPPINGS:
        prior_weight = protocol.prior.probability(mapping)
        for coin in itertools.product((0, 1), repeat=len(symbols)):
            weight = prior_weight
            consistent = True
            for symbol, flipped in zip(symbols, coin):
                emitted = mapping[value_index] ^ flipped
                weight *= flip if flipped else (1 - flip)
                if emitted != symbol:
                    consistent = False
                    break
            if not consistent:
                continue
            for answer in symbols[:-1]:
                weight *= rule.continue_probability(answer)
            if len(symbols) >= 10:
                # The ten-report cap ends the record regardless of the rule.
                pass
            else:
                weight *= rule.stop_probability(symbols[-1])
            total += weight
    return total


def small_protocol(direct=Fraction(3, 4), flip=Fraction(1, 10), rule=None) -> Protocol:
    return Protocol(
        prior=MappingPrior(direct),
        flip=flip,
        rule=rule if rule is not None else stop_on_one(),
    )
