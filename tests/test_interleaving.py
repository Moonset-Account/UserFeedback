"""Interleaving scenarios: late entry, re-attachment, gaps and same-minute exits."""

import unittest
from fractions import Fraction

from failure_survival import DataError, Failure, Observation, fit


def obs(start, end, **kwargs):
    return Observation(start=start, end=end, **kwargs)


class ReattachmentTests(unittest.TestCase):
    def test_same_failure_across_two_sessions_counts_once(self):
        failure = Failure(
            "f1",
            0,
            (obs(0, 3), obs(6, 12, recovered_at=9)),
        )
        result = fit([failure])
        (step,) = result.steps
        self.assertEqual(step.minute, 9)
        self.assertEqual(step.at_risk, ("f1",))
        self.assertEqual(step.recovered, ("f1",))
        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.records[0].spans, ((0, 3), (6, 12)))
        self.assertEqual(result.records[0].gaps, ((4, 5),))

    def test_reattach_finding_recovery_is_interval_not_exact(self):
        failure = Failure("f1", 0, (obs(0, 2), obs(8, 10, found_recovered=True)))
        result = fit([failure])
        self.assertEqual(result.steps, ())
        (case,) = result.interval_censored
        self.assertEqual((case.lower, case.upper), (3, 8))
        self.assertNotIn("f1", [c.failure_id for c in result.right_censored])

    def test_overlapping_and_reattached_sources_merge_into_one_failure(self):
        failure = Failure(
            "f1",
            0,
            (
                obs(0, 4),
                obs(2, 6),  # overlaps the first source
                obs(9, 14, recovered_at=11),  # re-attach after a gap
            ),
        )
        result = fit([failure, Failure("f2", 0, (obs(0, 20, recovered_at=11),))])
        self.assertEqual(result.records[0].spans, ((0, 6), (9, 14)))
        (step,) = result.steps
        self.assertEqual(step.at_risk, ("f1", "f2"))
        # Both failures are exactly observed recovering at minute 11.
        self.assertEqual(step.recovered, ("f1", "f2"))
        self.assertEqual(step.survival, Fraction(0, 1))


class SameMinuteExitTests(unittest.TestCase):
    def test_censored_failure_is_in_the_update_at_its_exit_minute(self):
        failures = [
            Failure("exits_here", 0, (obs(0, 4),)),
            Failure("recovers_here", 0, (obs(0, 8, recovered_at=4),)),
            Failure("later", 0, (obs(0, 8, recovered_at=6),)),
        ]
        result = fit(failures)
        first, second = result.steps
        self.assertEqual(first.at_risk, ("exits_here", "later", "recovers_here"))
        self.assertEqual(first.survival, Fraction(2, 3))
        self.assertEqual(second.at_risk, ("later",))
        self.assertEqual(second.recovered, ("later",))
        self.assertEqual(second.survival, Fraction(0, 1))

    def test_delay_entered_failure_joining_at_event_minute_is_at_risk(self):
        failures = [
            Failure("a", 0, (obs(0, 8, recovered_at=3),)),
            Failure("b", 3, (obs(3, 8),)),
        ]
        result = fit(failures)
        (step,) = result.steps
        self.assertEqual(step.at_risk, ("a", "b"))
        self.assertEqual(step.recovered, ("a",))
        self.assertEqual(step.survival, Fraction(1, 2))

    def test_failure_not_yet_attached_is_absent_from_risk_set(self):
        failures = [
            Failure("a", 0, (obs(0, 8, recovered_at=2),)),
            Failure("b", 5, (obs(5, 8),)),
        ]
        result = fit(failures)
        (step,) = result.steps
        self.assertEqual(step.at_risk, ("a",))
        self.assertEqual(step.survival, Fraction(0, 1))


class GapInterleavingTests(unittest.TestCase):
    def test_event_inside_one_failures_gap_excludes_it(self):
        failures = [
            Failure("in_gap", 0, (obs(0, 2), obs(6, 10, recovered_at=8))),
            Failure("visible", 0, (obs(0, 10, recovered_at=4),)),
            Failure("also_visible", 0, (obs(0, 9),)),
        ]
        result = fit(failures)
        first, second = result.steps
        self.assertEqual(first.minute, 4)
        self.assertEqual(first.at_risk, ("also_visible", "visible"))
        self.assertEqual(first.survival, Fraction(1, 2))
        self.assertEqual(second.minute, 8)
        # "in_gap" recovers exactly at 8; "also_visible" is still unresolved.
        self.assertEqual(second.at_risk, ("also_visible", "in_gap"))
        self.assertEqual(second.recovered, ("in_gap",))
        self.assertEqual(second.survival, Fraction(1, 2) * Fraction(1, 2))
        self.assertEqual(result.survival_at(7), Fraction(1, 2))

    def test_interval_case_can_still_be_in_an_earlier_risk_set(self):
        # "maybe" was seen unresolved through minute 7, so it belongs to the
        # risk set at minute 5 even though its exact recovery is unknown.
        failures = [
            Failure("maybe", 0, (obs(0, 7), obs(12, 15, found_recovered=True))),
            Failure("sure", 0, (obs(0, 10, recovered_at=5),)),
        ]
        result = fit(failures)
        (step,) = result.steps
        self.assertEqual(step.at_risk, ("maybe", "sure"))
        self.assertEqual(step.survival, Fraction(1, 2))
        (case,) = result.interval_censored
        self.assertEqual((case.lower, case.upper), (8, 12))

    def test_interval_recovery_minute_never_becomes_a_step(self):
        # Even when the interval collapses to one minute, it is reported as
        # interval censored, not as an exact recovery.
        failure = Failure("f1", 0, (obs(0, 2), obs(3, 6, found_recovered=True)))
        result = fit([failure, Failure("f2", 0, (obs(0, 10, recovered_at=4),))])
        (step,) = result.steps
        self.assertEqual(step.recovered, ("f2",))
        self.assertEqual(step.minute, 4)
        (case,) = result.interval_censored
        self.assertEqual((case.lower, case.upper), (3, 3))

    def test_many_sources_do_not_inflate_the_risk_set(self):
        failure = Failure(
            "f1",
            0,
            (
                obs(0, 5),
                obs(1, 4),
                obs(2, 6),
                obs(0, 3, recovered_at=3),
            ),
        )
        # A contradictory overlap (a plain source ending after an exact
        # event) must be rejected rather than silently inflating anything.
        with self.assertRaises(DataError):
            fit([failure])

    def test_agreement_across_sources_is_accepted(self):
        failure = Failure(
            "f1",
            0,
            (obs(0, 3, recovered_at=3), obs(0, 2), obs(1, 4, recovered_at=3)),
        )
        result = fit([failure])
        (step,) = result.steps
        self.assertEqual(step.at_risk, ("f1",))
        self.assertEqual(step.recovered, ("f1",))


class MultiFailureOrderingTests(unittest.TestCase):
    def test_risk_sets_follow_staggered_entries_and_exits(self):
        failures = [
            Failure("f1", 0, (obs(0, 12, recovered_at=2),)),
            Failure("f2", 0, (obs(0, 12, recovered_at=6),)),
            Failure("f3", 4, (obs(4, 12, recovered_at=6),)),
            Failure("f4", 0, (obs(0, 5),)),  # exits at minute 5
            Failure("f5", 0, (obs(0, 12, recovered_at=10),)),
        ]
        result = fit(failures)
        self.assertEqual([s.minute for s in result.steps], [2, 6, 10])

        s2, s6, s10 = result.steps
        self.assertEqual(s2.at_risk, ("f1", "f2", "f4", "f5"))
        self.assertEqual(s2.survival, Fraction(3, 4))

        # f4 left at minute 5; f3 joined at minute 4.
        self.assertEqual(s6.at_risk, ("f2", "f3", "f5"))
        self.assertEqual(s6.recovered, ("f2", "f3"))
        self.assertEqual(s6.survival, Fraction(3, 4) * Fraction(1, 3))

        self.assertEqual(s10.at_risk, ("f5",))
        self.assertEqual(s10.survival, Fraction(0, 1))

        self.assertEqual(result.survival_at(1), Fraction(1, 1))
        self.assertEqual(result.survival_at(2), Fraction(3, 4))
        self.assertEqual(result.survival_at(5), Fraction(3, 4))
        self.assertEqual(result.survival_at(6), Fraction(1, 4))
        self.assertEqual(result.survival_at(9), Fraction(1, 4))
        self.assertEqual(result.survival_at(10), Fraction(0, 1))

    def test_exact_fraction_denominators_are_kept(self):
        failures = [
            Failure("f1", 0, (obs(0, 10, recovered_at=1),)),
            Failure("f2", 0, (obs(0, 10, recovered_at=2),)),
            Failure("f3", 0, (obs(0, 10, recovered_at=3),)),
            Failure("f4", 0, (obs(0, 10),)),
            Failure("f5", 0, (obs(0, 10),)),
        ]
        result = fit(failures)
        self.assertEqual(result.steps[0].survival, Fraction(4, 5))
        self.assertEqual(result.steps[1].survival, Fraction(3, 5))
        # 4/5 * 3/4 * 2/3 = 2/5
        self.assertEqual(result.steps[2].survival, Fraction(2, 5))
        self.assertEqual(result.steps[2].survival_text, "2/5")


if __name__ == "__main__":
    unittest.main()
