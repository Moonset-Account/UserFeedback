"""Behavioural tests for the incremental survival estimator.

Run with:  python3 -m unittest discover -s tests -v
"""

import unittest
from fractions import Fraction

from failure_survival import (
    DataError,
    Failure,
    Observation,
    build_survival_curve,
    fit,
    gaps_in,
    merge_spans,
)


def obs(start, end, **kwargs):
    return Observation(start=start, end=end, **kwargs)


class MergeAndGapTests(unittest.TestCase):
    def test_overlapping_sources_collapse_to_one_span(self):
        observations = [obs(0, 4), obs(2, 7), obs(3, 5)]
        self.assertEqual(merge_spans(observations), ((0, 7),))

    def test_touching_spans_leave_no_unobserved_minute(self):
        # Minute 4 is covered by the first span and minute 5 by the second,
        # so no minute is missing between them.
        self.assertEqual(merge_spans([obs(0, 4), obs(5, 9)]), ((0, 9),))

    def test_real_gap_is_reported_inclusively(self):
        self.assertEqual(
            merge_spans([obs(0, 3), obs(7, 10)]), ((0, 3), (7, 10))
        )
        self.assertEqual(gaps_in([(0, 3), (7, 10)]), ((4, 6),))

    def test_no_gap(self):
        self.assertEqual(gaps_in([(0, 5)]), ())


class ExactRecoveryTests(unittest.TestCase):
    def test_single_failure_complete_observation(self):
        result = fit([Failure("f1", 0, (obs(0, 10, recovered_at=4),))])
        (step,) = result.steps
        self.assertEqual(step.minute, 4)
        self.assertEqual(step.at_risk, ("f1",))
        self.assertEqual(step.recovered, ("f1",))
        self.assertEqual(step.survival, Fraction(0, 1))
        self.assertEqual(result.survival_at(3), Fraction(1, 1))
        self.assertEqual(result.recovery_probability(4), Fraction(1, 1))

    def test_two_events_at_same_minute_share_one_update(self):
        result = fit(
            [
                Failure("f1", 0, (obs(0, 10, recovered_at=4),)),
                Failure("f2", 0, (obs(0, 10, recovered_at=4),)),
                Failure("f3", 0, (obs(0, 10),)),
            ]
        )
        (step,) = result.steps
        self.assertEqual(step.at_risk, ("f1", "f2", "f3"))
        self.assertEqual(step.recovered, ("f1", "f2"))
        self.assertEqual(step.at_risk_count, 3)
        self.assertEqual(step.recovered_count, 2)
        self.assertEqual(step.fraction_removed, Fraction(2, 3))
        self.assertEqual(step.survival, Fraction(1, 3))
        self.assertEqual(step.survival_text, "1/3")

    def test_duplicate_exact_minutes_across_sources_agree(self):
        failure = Failure(
            "f1", 0, (obs(0, 2, recovered_at=2), obs(1, 5, recovered_at=2))
        )
        result = fit([failure])
        self.assertEqual(result.steps[0].recovered, ("f1",))
        self.assertEqual(result.steps[0].survival, Fraction(0, 1))

    def test_overlapping_sources_count_failure_once_in_risk_set(self):
        failures = [
            Failure("f1", 0, (obs(0, 2, recovered_at=2), obs(1, 4, recovered_at=2))),
            Failure("f2", 0, (obs(0, 3),)),
            Failure("f3", 0, (obs(0, 2, recovered_at=2),)),
        ]
        result = fit(failures)
        (step,) = result.steps
        self.assertEqual(step.at_risk, ("f1", "f2", "f3"))
        self.assertEqual(step.survival, Fraction(1, 3))


class IncompleteObservationTests(unittest.TestCase):
    def test_delayed_entry_is_not_at_risk_before_attachment(self):
        failures = [
            Failure("early", 0, (obs(0, 10, recovered_at=3),)),
            Failure("late", 2, (obs(2, 10, recovered_at=3),)),
        ]
        result = fit(failures)
        (step,) = result.steps
        # "late" only attaches at minute 2 and is covered at minute 3.
        self.assertEqual(step.at_risk, ("early", "late"))
        self.assertEqual(step.survival, Fraction(0, 1))

    def test_delayed_entry_not_counted_when_event_precedes_attachment(self):
        failures = [
            Failure("early", 0, (obs(0, 10, recovered_at=2),)),
            Failure("late", 5, (obs(5, 10),)),
        ]
        result = fit(failures)
        (step,) = result.steps
        self.assertEqual(step.minute, 2)
        self.assertEqual(step.at_risk, ("early",))
        self.assertEqual(step.survival, Fraction(0, 1))

    def test_right_censored_failure_remains_at_risk_through_last_minute(self):
        failures = [
            Failure("f1", 0, (obs(0, 5),)),
            Failure("f2", 0, (obs(0, 10, recovered_at=5),)),
        ]
        result = fit(failures)
        (step,) = result.steps
        # f1 stops being observed at minute 5 and still counts in that update.
        self.assertEqual(step.at_risk, ("f1", "f2"))
        self.assertEqual(step.survival, Fraction(1, 2))
        # After minute 5 the censored failure is gone.
        self.assertEqual(
            [s.at_risk for s in result.steps if s.minute > 5], []
        )

    def test_failure_leaves_risk_set_only_after_exit_update(self):
        failures = [
            Failure("f1", 0, (obs(0, 3),)),
            Failure("f2", 0, (obs(0, 3, recovered_at=3),)),
            Failure("f3", 0, (obs(0, 10, recovered_at=7),)),
        ]
        result = fit(failures)
        first, second = result.steps
        self.assertEqual(first.minute, 3)
        self.assertEqual(first.at_risk, ("f1", "f2", "f3"))
        self.assertEqual(first.survival, Fraction(2, 3))
        self.assertEqual(second.minute, 7)
        self.assertEqual(second.at_risk, ("f3",))
        self.assertEqual(second.survival, Fraction(2, 3) * Fraction(0, 1))

    def test_failure_in_unobserved_gap_is_not_at_risk_during_gap(self):
        failures = [
            Failure("gapped", 0, (obs(0, 3), obs(7, 12, recovered_at=9))),
            Failure("plain", 0, (obs(0, 12, recovered_at=4),)),
        ]
        result = fit(failures)
        first, second = result.steps
        self.assertEqual(first.minute, 4)
        self.assertEqual(first.at_risk, ("plain",))  # gapped is unobserved at 4
        self.assertEqual(second.minute, 9)
        self.assertEqual(second.at_risk, ("gapped",))
        self.assertEqual(first.survival, Fraction(0, 1))


class IntervalCensoringTests(unittest.TestCase):
    def test_recovery_in_gap_reported_separately_not_as_exact_minute(self):
        failures = [
            Failure("gapped", 0, (obs(0, 3), obs(7, 10, found_recovered=True))),
            Failure("exact", 0, (obs(0, 10, recovered_at=4),)),
        ]
        result = fit(failures)
        (step,) = result.steps
        self.assertEqual(step.minute, 4)
        # The gapped failure is at risk only up to minute 3.
        self.assertEqual(step.at_risk, ("exact",))
        (case,) = result.interval_censored
        self.assertEqual(case.failure_id, "gapped")
        self.assertEqual((case.lower, case.upper), (4, 7))
        self.assertEqual(case.width, 4)
        self.assertEqual(case.observed_unresolved_until, 3)
        self.assertEqual(case.source_attach_minute, 7)
        self.assertNotIn("gapped", [fid for s in result.steps for fid in s.recovered])

    def test_found_recovered_after_true_gap_is_interval_even_if_narrow(self):
        failure = Failure("f1", 0, (obs(0, 3), obs(4, 6, found_recovered=True)))
        result = fit([failure])
        self.assertEqual(result.steps, ())
        (case,) = result.interval_censored
        self.assertEqual((case.lower, case.upper), (4, 4))
        self.assertEqual(case.width, 1)

    def test_found_recovered_on_first_attachment_still_interval(self):
        # Source attaches at minute 5 and finds the failure already recovered
        # while nothing else observed it; recovery is in [6, 5]?  No: onset 0
        # and no unresolved observation means lower bound is onset + 1.
        failure = Failure("f1", 0, (obs(5, 8, found_recovered=True),))
        result = fit([failure])
        (case,) = result.interval_censored
        self.assertEqual((case.lower, case.upper), (1, 5))

    def test_exact_recovery_from_later_source_overrides_found_recovered(self):
        # The re-attaching source only finds the failure recovered at minute
        # 6; a different source pinned the recovery to minute 5.
        failure = Failure(
            "f1",
            0,
            (obs(0, 3), obs(6, 8, found_recovered=True), obs(0, 10, recovered_at=5)),
        )
        result = fit([failure])
        (step,) = result.steps
        self.assertEqual(step.minute, 5)
        self.assertEqual(step.recovered, ("f1",))
        self.assertEqual(result.interval_censored, ())

    def test_found_recovered_attach_before_exact_minute_is_contradictory(self):
        # A source attaching at minute 4 cannot have found a failure whose
        # recovery a different source observed at minute 5.
        with self.assertRaises(DataError):
            fit(
                [
                    Failure(
                        "f1",
                        0,
                        (obs(4, 8, found_recovered=True), obs(0, 10, recovered_at=5)),
                    )
                ]
            )


class HandComputedCurveTests(unittest.TestCase):
    """A fully worked example, asserted step by step against fractions."""

    def build(self):
        return fit(
            [
                Failure("f1", 0, (obs(0, 10, recovered_at=4),)),
                Failure("f2", 0, (obs(0, 10, recovered_at=4),)),
                Failure("f3", 0, (obs(0, 3), obs(7, 12, recovered_at=9))),
                Failure("f4", 0, (obs(0, 3), obs(7, 8, found_recovered=True))),
                Failure("f5", 2, (obs(2, 10),)),
            ]
        )

    def test_steps_match_hand_computation(self):
        result = self.build()
        self.assertEqual([s.minute for s in result.steps], [4, 9])
        first, second = result.steps
        self.assertEqual(first.at_risk, ("f1", "f2", "f5"))
        self.assertEqual(first.recovered, ("f1", "f2"))
        self.assertEqual(first.survival, Fraction(1, 3))
        self.assertEqual(second.at_risk, ("f3", "f5"))
        self.assertEqual(second.recovered, ("f3",))
        self.assertEqual(second.survival, Fraction(1, 6))

    def test_survival_lookup_and_recovery_probability(self):
        result = self.build()
        self.assertEqual(result.survival_at(0), Fraction(1, 1))
        self.assertEqual(result.survival_at(3), Fraction(1, 1))
        self.assertEqual(result.survival_at(4), Fraction(1, 3))
        self.assertEqual(result.survival_at(8), Fraction(1, 3))
        self.assertEqual(result.survival_at(9), Fraction(1, 6))
        self.assertEqual(result.survival_at(100), Fraction(1, 6))
        self.assertEqual(result.recovery_probability(4), Fraction(2, 3))
        self.assertEqual(result.recovery_probability(9), Fraction(5, 6))

    def test_interval_and_right_censored_are_classified(self):
        result = self.build()
        (case,) = result.interval_censored
        self.assertEqual((case.failure_id, case.lower, case.upper), ("f4", 4, 7))
        (censor,) = result.right_censored
        self.assertEqual((censor.failure_id, censor.last_observed_minute), ("f5", 10))

    def test_step_at_helper(self):
        result = self.build()
        self.assertEqual(result.step_at(4).survival, Fraction(1, 3))
        with self.assertRaises(KeyError):
            result.step_at(5)


class EdgeCaseTests(unittest.TestCase):
    def test_no_failures_yields_unit_curve(self):
        result = fit([])
        self.assertEqual(result.steps, ())
        self.assertEqual(result.survival_at(10), Fraction(1, 1))
        self.assertEqual(result.recovery_probability(10), Fraction(0, 1))

    def test_all_right_censored_yields_no_steps(self):
        result = fit([Failure("f1", 0, (obs(0, 5),)), Failure("f2", 0, (obs(2, 9),))])
        self.assertEqual(result.steps, ())
        self.assertEqual(len(result.right_censored), 2)

    def test_failure_recovered_at_first_covered_minute(self):
        result = fit([Failure("f1", 2, (obs(2, 6, recovered_at=2),))])
        (step,) = result.steps
        self.assertEqual(step.minute, 2)
        self.assertEqual(step.survival, Fraction(0, 1))

    def test_recovery_at_last_covered_minute(self):
        result = fit([Failure("f1", 0, (obs(0, 6, recovered_at=6),))])
        (step,) = result.steps
        self.assertEqual(step.minute, 6)
        self.assertEqual(step.at_risk, ("f1",))

    def test_build_survival_curve_alias(self):
        failures = [Failure("f1", 0, (obs(0, 4, recovered_at=2),))]
        self.assertEqual(build_survival_curve(failures).steps, fit(failures).steps)

    def test_interval_censored_does_not_affect_survival_steps(self):
        with_interval = fit(
            [
                Failure("a", 0, (obs(0, 3, recovered_at=2),)),
                Failure("b", 0, (obs(0, 1), obs(6, 8, found_recovered=True))),
            ]
        )
        without = fit([Failure("a", 0, (obs(0, 3, recovered_at=2),))])
        # "b" was last seen unresolved at minute 1, so it has left the risk
        # set by minute 2 and its gap recovery adds no exact step.
        self.assertEqual(with_interval.steps[0].at_risk, ("a",))
        self.assertEqual(with_interval.steps[0].survival, without.steps[0].survival)
        (case,) = with_interval.interval_censored
        self.assertEqual((case.failure_id, case.lower, case.upper), ("b", 2, 6))


class ValidationTests(unittest.TestCase):
    def test_observation_requires_start_less_than_end(self):
        with self.assertRaises(DataError):
            Observation(start=5, end=5)

    def test_observation_recovered_at_must_be_inside_span(self):
        with self.assertRaises(DataError):
            Observation(start=0, end=4, recovered_at=7)

    def test_observation_rejects_non_integer_minutes(self):
        with self.assertRaises(DataError):
            Observation(start=0.5, end=3)

    def test_failure_rejects_observation_before_onset(self):
        with self.assertRaises(DataError):
            Failure("f1", 3, (obs(2, 8),))

    def test_failure_rejects_no_observations(self):
        with self.assertRaises(DataError):
            Failure("f1", 0, ())

    def test_failure_rejects_blank_id(self):
        with self.assertRaises(DataError):
            Failure("  ", 0, (obs(0, 4),))

    def test_conflicting_exact_recovery_times(self):
        with self.assertRaises(DataError):
            fit([Failure("f1", 0, (obs(0, 3, recovered_at=2), obs(0, 3, recovered_at=3)))])

    def test_plain_observation_contradicts_exact_event(self):
        # This source observed minutes 0..5 without a recovery, yet another
        # source reports recovery at minute 4.
        with self.assertRaises(DataError):
            fit([Failure("f1", 0, (obs(0, 5), obs(0, 6, recovered_at=4)))])

    def test_found_recovered_contradicts_exact_event(self):
        with self.assertRaises(DataError):
            fit(
                [
                    Failure(
                        "f1",
                        0,
                        (obs(0, 3, found_recovered=True), obs(0, 8, recovered_at=5)),
                    )
                ]
            )

    def test_found_recovered_before_onset_is_rejected(self):
        with self.assertRaises(DataError):
            fit([Failure("f1", 4, (obs(4, 8, found_recovered=True),))])

    def test_unresolved_after_a_found_recovered_attach_is_rejected(self):
        with self.assertRaises(DataError):
            fit(
                [
                    Failure(
                        "f1",
                        0,
                        (obs(0, 6), obs(5, 9, found_recovered=True)),
                    )
                ]
            )

    def test_duplicate_failure_ids_rejected(self):
        with self.assertRaises(DataError):
            fit([Failure("f1", 0, (obs(0, 3),)), Failure("f1", 0, (obs(0, 3),))])

    def test_negative_survival_lookup_rejected(self):
        with self.assertRaises(DataError):
            fit([Failure("f1", 0, (obs(0, 3, recovered_at=2),))]).survival_at(-1)

    def test_boolean_minute_rejected(self):
        with self.assertRaises(DataError):
            Observation(start=False, end=3)


if __name__ == "__main__":
    unittest.main()
