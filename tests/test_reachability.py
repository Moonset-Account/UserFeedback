"""Reachability and witness tests, cross-checked against a brute-force oracle."""

from __future__ import annotations

import unittest

from threshold_acceptance import (
    Decision,
    Interval,
    Thresholds,
    Trial,
    achievable_outcomes,
    decide,
    witness_readings,
)
from threshold_acceptance.errors import ThresholdError

from _oracle import brute_outcomes


def _trial(**kw):
    kw.setdefault("site", "S")
    kw.setdefault("genuine", True)
    kw.setdefault("attempts", 2)
    return Trial(**kw)


class ReachabilityFormulaTests(unittest.TestCase):
    """Hand-computed special cases of the closed-form reachability."""

    def test_accept_reachable_when_high_plus_bias_reaches_line(self):
        t = _trial(interval=Interval(50, 68))
        th = Thresholds(70, 40)
        # 68 + 2 == 70 reaches the accept line only via positive bias.
        self.assertIn(Decision.ACCEPT, achievable_outcomes(t, th, 2))
        self.assertNotIn(Decision.ACCEPT, achievable_outcomes(t, th, 1))

    def test_accept_excludes_other_outcomes_when_interval_always_above(self):
        t = _trial(interval=Interval(80, 99))
        th = Thresholds(70, 40)
        self.assertEqual(
            achievable_outcomes(t, th, 0), frozenset({Decision.ACCEPT})
        )

    def test_reject_requires_retry(self):
        single = _trial(interval=Interval(0, 10), attempts=1)
        retry = _trial(interval=Interval(0, 10), attempts=2)
        th = Thresholds(70, 40)
        self.assertNotIn(Decision.REJECT, achievable_outcomes(single, th, 0))
        self.assertIn(Decision.REJECT, achievable_outcomes(retry, th, 0))

    def test_reject_needs_low_minus_bias_below_strict_line(self):
        # low == reject line and no negative bias: cannot go below it.
        t = _trial(interval=Interval(40, 60))
        th = Thresholds(70, 40)
        self.assertNotIn(Decision.REJECT, achievable_outcomes(t, th, 0))
        self.assertIn(Decision.REJECT, achievable_outcomes(t, th, 1))

    def test_manual_needs_a_gap_between_reject_and_accept(self):
        t = _trial(interval=Interval(20, 60))
        coincident = Thresholds(50, 50)
        # Coincident bands: every below-accept value is also below reject, so
        # the retry either accepts or rejects; manual is unreachable.
        self.assertNotIn(
            Decision.MANUAL, achievable_outcomes(t, coincident, 0)
        )
        self.assertIn(
            Decision.MANUAL, achievable_outcomes(t, Thresholds(70, 40), 0)
        )

    def test_single_attempt_below_accept_is_manual(self):
        t = _trial(interval=Interval(20, 60), attempts=1)
        th = Thresholds(70, 40)
        self.assertEqual(
            achievable_outcomes(t, th, 0),
            frozenset({Decision.MANUAL}),
        )


class ReachabilityMatchesBruteForceTests(unittest.TestCase):
    """Exhaustive small-domain agreement with the literal definition."""

    def test_all_small_cases(self):
        mismatches = []
        for low in range(0, 6):
            for high in range(low, 6):
                for attempts in (1, 2):
                    for accept in range(0, 7):
                        for reject in range(0, accept + 1):
                            for bias_limit in range(0, 3):
                                trial = _trial(
                                    interval=Interval(low, high),
                                    attempts=attempts,
                                )
                                thresholds = Thresholds(accept, reject)
                                got = set(
                                    achievable_outcomes(
                                        trial, thresholds, bias_limit
                                    )
                                )
                                expected = brute_outcomes(
                                    trial, thresholds, bias_limit
                                )
                                if got != expected:
                                    mismatches.append(
                                        (
                                            trial,
                                            thresholds,
                                            bias_limit,
                                            sorted(d.value for d in got),
                                            sorted(d.value for d in expected),
                                        )
                                    )
        self.assertEqual(mismatches[:5], [], f"{len(mismatches)} mismatches")


class WitnessTests(unittest.TestCase):
    """Every realisable outcome must have a self-consistent witness."""

    def test_witness_respects_interval_bias_and_decision(self):
        checked = 0
        for low in range(0, 6):
            for high in range(low, 6):
                for attempts in (1, 2):
                    for accept in range(0, 7):
                        for reject in range(0, accept + 1):
                            for bias_limit in range(0, 3):
                                trial = _trial(
                                    interval=Interval(low, high),
                                    attempts=attempts,
                                )
                                thresholds = Thresholds(accept, reject)
                                outcomes = achievable_outcomes(
                                    trial, thresholds, bias_limit
                                )
                                for outcome in outcomes:
                                    checked += 1
                                    raw, bias, effective = witness_readings(
                                        trial, outcome, thresholds, bias_limit
                                    )
                                    # readings stay inside the interval
                                    for value in raw:
                                        self.assertIn(value, trial.interval)
                                    # single bias, bounded, identical for all
                                    self.assertGreaterEqual(bias, -bias_limit)
                                    self.assertLessEqual(bias, bias_limit)
                                    self.assertEqual(
                                        effective,
                                        tuple(v + bias for v in raw),
                                    )
                                    # replaying through the policy gives the
                                    # intended decision
                                    self.assertIs(
                                        decide(effective, thresholds), outcome
                                    )
                                    # single-attempt witnesses never use 2 reads
                                    if attempts == 1:
                                        self.assertEqual(len(raw), 1)
        self.assertGreater(checked, 1000)

    def test_unrealisable_outcome_raises(self):
        t = _trial(interval=Interval(80, 99))
        th = Thresholds(70, 40)
        with self.assertRaises(ThresholdError):
            witness_readings(t, Decision.MANUAL, th, 0)
        with self.assertRaises(ThresholdError):
            witness_readings(t, Decision.REJECT, th, 0)

    def test_negative_bias_limit_rejected(self):
        t = _trial(interval=Interval(0, 10))
        with self.assertRaises(ThresholdError):
            achievable_outcomes(t, Thresholds(70, 40), -1)
        with self.assertRaises(ThresholdError):
            achievable_outcomes(t, Thresholds(70, 40), True)  # bool is not int


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
