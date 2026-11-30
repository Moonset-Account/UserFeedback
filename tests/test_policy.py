"""Tests for the reader policy itself (:func:`decide`)."""

from __future__ import annotations

import unittest

from threshold_acceptance import Decision, Thresholds, decide
from threshold_acceptance.errors import ThresholdError

T = Thresholds(accept_at=70, reject_below=40)


class DecidePolicyTests(unittest.TestCase):
    def test_first_reading_at_accept_line_accepts_immediately(self):
        self.assertIs(decide((70,), T), Decision.ACCEPT)
        self.assertIs(decide((95,), T), Decision.ACCEPT)
        # Even a second reading that would have been low is irrelevant.
        self.assertIs(decide((70, 0), T), Decision.ACCEPT)

    def test_first_below_accept_second_at_or_above_accepts(self):
        self.assertIs(decide((69, 70), T), Decision.ACCEPT)
        self.assertIs(decide((39, 80), T), Decision.ACCEPT)

    def test_both_below_reject_line_rejects(self):
        self.assertIs(decide((39, 39), T), Decision.REJECT)
        self.assertIs(decide((0, 39), T), Decision.REJECT)
        self.assertIs(decide((-100, 39), T), Decision.REJECT)

    def test_reject_line_is_strict(self):
        # Exactly at the reject line is not "below" it -> manual.
        self.assertIs(decide((40, 40), T), Decision.MANUAL)
        self.assertIs(decide((39, 40), T), Decision.MANUAL)

    def test_mixed_band_goes_to_manual(self):
        self.assertIs(decide((39, 50), T), Decision.MANUAL)
        self.assertIs(decide((50, 39), T), Decision.MANUAL)
        self.assertIs(decide((69, 69), T), Decision.MANUAL)

    def test_single_reading_below_accept_is_manual(self):
        self.assertIs(decide((69,), T), Decision.MANUAL)
        self.assertIs(decide((0,), T), Decision.MANUAL)
        # A single reading can never be rejected: there is no second reading.
        self.assertIsNot(decide((0,), T), Decision.REJECT)

    def test_single_retry_only_once(self):
        with self.assertRaises(ThresholdError):
            decide((10, 20, 30), T)
        with self.assertRaises(ThresholdError):
            decide((), T)

    def test_non_integer_readings_rejected(self):
        with self.assertRaises(ThresholdError):
            decide((70.5,), T)
        with self.assertRaises(ThresholdError):
            decide((True,), T)


class ThresholdValidationTests(unittest.TestCase):
    def test_reject_above_accept_rejected(self):
        with self.assertRaises(ThresholdError):
            Thresholds(accept_at=50, reject_below=51)

    def test_equal_thresholds_allowed(self):
        pair = Thresholds(accept_at=50, reject_below=50)
        self.assertEqual((pair.accept_at, pair.reject_below), (50, 50))
        self.assertIs(decide((50,), pair), Decision.ACCEPT)
        # Below 50 is below both lines at once, so a failed retry rejects.
        self.assertIs(decide((49, 49), pair), Decision.REJECT)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
