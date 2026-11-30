"""Coordinator coordination: re-dispatch, cancellation, staleness, same tick."""

from __future__ import annotations

import unittest

import normstats
from helpers import WorkspaceCase
from reference import ref_mean_popvar


class StalenessTests(WorkspaceCase):
    def test_out_of_order_reports_are_accepted(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 3)
        self.assertTrue(norm.submit(self.attempt("s", 3, 1, c=self.summary([5.0]))).accepted)
        self.assertTrue(norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0]))).accepted)
        self.assertTrue(norm.submit(self.attempt("s", 2, 1, c=self.summary([3.0]))).accepted)
        result = norm.commit("s")
        self.assertStatsClose(result.stats, "c", 3.0, 8.0 / 3.0, count=3)

    def test_superseded_attempt_is_stale(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 2)
        norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0, 2.0])))
        new_attempt = norm.reassign("s", 1)
        self.assertEqual(new_attempt, 2)
        late = norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0, 2.0])))
        self.assertEqual(late.status, normstats.STALE)
        self.assertEqual(late.reason, "superseded")
        # The replacement is accepted and supersedes the dropped attempt.
        self.assertTrue(norm.submit(
            self.attempt("s", 1, new_attempt, c=self.summary([7.0, 9.0]))
        ).accepted)

    def test_reassign_before_any_report_supersedes_attempt_one(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        issued = norm.reassign("s", 1)
        self.assertEqual(issued, 2)
        stale = norm.submit(self.attempt("s", 1, 1, c=self.summary([4.0])))
        self.assertEqual(stale.reason, "superseded")
        self.assertTrue(norm.submit(
            self.attempt("s", 1, issued, c=self.summary([6.0]))
        ).accepted)
        self.assertStatsClose(norm.commit("s").stats, "c", 6.0, 0.0, count=1)

    def test_reassign_repeatedly_increments(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        issued = [norm.reassign("s", 1) for _ in range(3)]
        self.assertEqual(issued, [2, 3, 4])
        for attempt_no in (1, 2, 3):
            self.assertEqual(
                norm.submit(self.attempt("s", 1, attempt_no,
                                         c=self.summary([1.0]))).reason,
                "superseded")
        self.assertTrue(norm.submit(
            self.attempt("s", 1, 4, c=self.summary([2.0, 6.0]))).accepted)
        self.assertStatsClose(norm.commit("s").stats, "c", 4.0, 4.0, count=2)

    def test_duplicate_report_is_recognised(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        report = self.attempt("s", 1, 1, c=self.summary([1.0, 2.0]))
        self.assertEqual(norm.submit(report).status, normstats.ACCEPTED)
        self.assertEqual(norm.submit(report).status, normstats.DUPLICATE)
        self.assertStatsClose(norm.commit("s").stats, "c", 1.5, 0.25, count=2)

    def test_conflicting_duplicate_raises(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0, 2.0])))
        with self.assertRaises(normstats.ConflictError):
            norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0, 3.0])))

    def test_late_report_after_commit_is_stale(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0, 2.0])))
        norm.commit("s")
        late = norm.submit(self.attempt("s", 1, 2, c=self.summary([9.0])))
        self.assertEqual(late.reason, "step_committed")

    def test_unknown_step_and_slot_are_stale(self) -> None:
        norm = self.normalizer()
        self.assertEqual(
            norm.submit(self.attempt("ghost", 1, 1, c=self.summary([1.0]))).reason,
            "unknown_step")
        norm.announce("s", 2)
        self.assertEqual(
            norm.submit(self.attempt("s", 9, 1, c=self.summary([1.0]))).reason,
            "unknown_slot")


class CancellationTests(WorkspaceCase):
    def test_cancelled_step_never_reaches_running_stats(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 2)
        norm.submit(self.attempt("s", 1, 1, c=self.summary([1.0, 2.0, 3.0])))
        norm.cancel("s")
        self.assertEqual(norm.step_status("s"), normstats.CANCELLED)
        late = norm.submit(self.attempt("s", 2, 1, c=self.summary([4.0, 5.0])))
        self.assertEqual(late.reason, "step_cancelled")
        with self.assertRaises(normstats.StepStateError):
            norm.commit("s")
        self.assertEqual(norm.running("c").count, 0)

    def test_cancel_then_next_step_uses_only_new_samples(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 1)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([100.0, 200.0])))
        norm.cancel("s1")
        norm.announce("s2", 1)
        norm.submit(self.attempt("s2", 1, 1, c=self.summary([1.0, 2.0, 3.0])))
        result = norm.commit("s2")
        self.assertStatsClose(result.stats, "c", 2.0, 2.0 / 3.0, count=3)
        self.assertClose(norm.running("c").variance, 1.0)

    def test_cancel_is_idempotent(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        norm.cancel("s")
        norm.cancel("s")  # no error
        self.assertTrue(norm.is_cancelled("s"))


class SameTickTests(WorkspaceCase):
    def test_reassign_and_old_report_in_same_tick_is_stale(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 2)
        old = self.attempt("s", 1, 1, c=self.summary([1.0, 2.0]))
        tick = norm.tick(decisions=[(normstats.REASSIGN, "s", 1)],
                         reports=[old,
                                  self.attempt("s", 2, 1,
                                               c=self.summary([3.0, 4.0]))])
        self.assertEqual(tick.reports[0].status, normstats.STALE)
        self.assertEqual(tick.reports[0].reason, "superseded")
        self.assertEqual(tick.reports[1].status, normstats.ACCEPTED)
        new_attempt = tick.decisions[0].attempt_no
        self.assertEqual(new_attempt, 2)
        norm.submit(self.attempt("s", 1, new_attempt, c=self.summary([10.0])))
        result = norm.commit("s")
        # Only the replacement (10.0) and slot 2 (3.0, 4.0) count.
        mean, popvar = ref_mean_popvar([10.0, 3.0, 4.0])
        self.assertStatsClose(result.stats, "c", mean, popvar, count=3)

    def test_cancel_and_report_in_same_tick_is_stale(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        tick = norm.tick(decisions=[(normstats.CANCEL, "s")],
                         reports=[self.attempt("s", 1, 1,
                                               c=self.summary([1.0, 2.0]))])
        self.assertEqual(tick.reports[0].status, normstats.STALE)
        self.assertEqual(tick.reports[0].reason, "step_cancelled")
        self.assertEqual(norm.running("c").count, 0)

    def test_assignment_and_report_in_same_tick_accepts_report(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        tick = norm.tick(decisions=[], reports=[
            self.attempt("s", 1, 1, c=self.summary([2.0, 4.0]))])
        self.assertEqual(tick.reports[0].status, normstats.ACCEPTED)
        self.assertStatsClose(norm.commit("s").stats, "c", 3.0, 1.0, count=2)

    def test_tick_rejects_unknown_decision(self) -> None:
        norm = self.normalizer()
        norm.announce("s", 1)
        with self.assertRaises(normstats.StatsError):
            norm.tick(decisions=[("explode", "s")])


if __name__ == "__main__":
    unittest.main()
