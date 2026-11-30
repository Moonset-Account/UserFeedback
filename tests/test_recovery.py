"""Crash recovery from the commit log, and interspersed trajectories.

The trajectories exercise the three cases named in the brief together:
unequal micro-batch sizes, a channel that is all padding, and a re-dispatch
that lands in the same tick as the superseded attempt's report.  Every
trajectory is compared against a single-process fold of the *effective*
(accepted) samples.
"""

from __future__ import annotations

import json
import os
import unittest

import normstats
from helpers import WorkspaceCase
from reference import SplitRNG, ref_mean_popvar, ref_unbiased_var


class RecoveryTests(WorkspaceCase):
    def test_restart_restores_running_state(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 2)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([1.0, 2.0])))
        norm.submit(self.attempt("s1", 2, 1, c=self.summary([3.0, 4.0])))
        norm.commit("s1")
        before = norm.running("c")

        revived = self.normalizer()
        self.assertEqual(revived.running("c"), before)
        self.assertEqual(revived.step_status("s1"), normstats.COMMITTED)
        self.assertEqual(revived.current_attempt("s1", 1), 1)

    def test_commit_after_recovery_never_double_applies(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 1)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([1.0, 3.0])))
        norm.commit("s1")
        variance = norm.running("c").variance
        # Simulate a crash right after commit, then a coordinator that
        # retries the commit on restart: it must be a no-op.
        for _ in range(3):
            revived = self.normalizer()
            revived.commit("s1")
            self.assertEqual(revived.running("c").variance, variance)
            self.assertEqual(revived.running("c").count, 2)

    def test_open_step_survives_crash(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 3)
        norm.submit(self.attempt("s1", 2, 1, c=self.summary([5.0, 6.0])))
        norm.reassign("s1", 1)
        norm.submit(self.attempt("s1", 1, 2, c=self.summary([7.0])))
        revived = self.normalizer()
        self.assertEqual(revived.step_status("s1"), normstats.OPEN)
        self.assertEqual(revived.current_attempt("s1", 1), 2)
        self.assertEqual(revived.current_attempt("s1", 2), 1)
        # Slot 1's old attempt 1 is still stale after recovery.
        self.assertEqual(
            revived.submit(self.attempt("s1", 1, 1, c=self.summary([1.0]))).reason,
            "superseded")
        revived.submit(self.attempt("s1", 3, 1, c=self.summary([9.0])))
        result = revived.commit("s1")
        mean, popvar = ref_mean_popvar([7.0, 5.0, 6.0, 9.0])
        self.assertStatsClose(result.stats, "c", mean, popvar, count=4)

    def test_cancelled_step_stays_cancelled_after_crash(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 1)
        norm.cancel("s1")
        revived = self.normalizer()
        self.assertTrue(revived.is_cancelled("s1"))
        with self.assertRaises(normstats.StepStateError):
            revived.commit("s1")

    def test_truncated_trailing_record_is_ignored(self) -> None:
        """A torn append is discarded; everything before it survives."""
        norm = self.normalizer()
        norm.announce("s1", 1)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([2.0, 4.0])))
        path = self.log_path()
        with open(path, "a", encoding="utf-8") as handle:
            handle.write('{"crc": 0, "body": "torn')
        revived = self.normalizer()
        self.assertEqual(revived.current_attempt("s1", 1), 1)
        revived.commit("s1")
        self.assertClose(revived.running("c").variance, 2.0)

    def test_append_after_torn_tail_recovers_cleanly(self) -> None:
        """The torn tail is truncated so later appends are real records."""
        norm = self.normalizer()
        norm.announce("s1", 1)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([1.0, 2.0])))
        path = self.log_path()
        with open(path, "a", encoding="utf-8") as handle:
            handle.write('{"crc":')
        revived = self.normalizer()
        # New writes must land on a clean line boundary and be replayable.
        revived.commit("s1")
        twice = self.normalizer()
        self.assertEqual(twice.step_status("s1"), normstats.COMMITTED)
        self.assertClose(twice.running("c").variance, 0.5)
        # And a second restart still agrees (no glued records).
        thrice = self.normalizer()
        self.assertEqual(thrice.running("c"), twice.running("c"))

    def test_corrupt_middle_record_raises(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 1)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([2.0, 4.0])))
        path = self.log_path()
        with open(path, "a", encoding="utf-8") as handle:
            handle.write('{"crc": 1, "body": "garbage"}\n')
        norm.announce("s2", 1)
        with self.assertRaises(normstats.CorruptLogError):
            self.normalizer()

    def test_recovery_after_reassign_and_commit_of_next_step(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 2)
        norm.submit(self.attempt("s1", 1, 1, c=self.summary([1.0, 2.0])))
        norm.submit(self.attempt("s1", 2, 1, c=self.summary([3.0])))
        norm.commit("s1")
        norm.announce("s2", 1)
        norm.submit(self.attempt("s2", 1, 1, c=self.summary([4.0, 5.0, 6.0])))
        norm.commit("s2")
        expected = norm.running("c")
        revived = self.normalizer()
        self.assertEqual(revived.running("c"), expected)
        self.assertEqual(revived.closed_steps(), ["s1", "s2"])


class InterspersedTrajectoryTests(WorkspaceCase):
    def _drive(self, norm, plan):
        """Feed a mixed report/decision plan; return the accepted attempts."""
        accepted = {}
        for item in plan:
            if item[0] == "report":
                _, step, slot, attempt_no, values, padding = item
                report = self.attempt(step, slot, attempt_no,
                                      c=self.summary(values, padding=padding))
                result = norm.submit(report)
                if result.accepted:
                    accepted[(step, slot)] = (values, padding)
            elif item[0] == "reassign":
                _, step, slot = item
                norm.reassign(step, slot)
                accepted.pop((step, slot), None)
            elif item[0] == "cancel":
                norm.cancel(item[1])
                accepted = {k: v for k, v in accepted.items() if k[0] != item[1]}
        return accepted

    def test_unequal_batches_padding_and_same_tick_reassignment(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 3)
        plan = [
            # slot 1 arrives early with a small micro-batch;
            ("report", "s1", 1, 1, [1.0, 2.0], 0),
            # slot 3 is the padded tail and is told to be all padding for the
            # unrelated channel "tail";
            ("report", "s1", 3, 1, [], 7),
            # slot 2 reports, then the coordinator re-dispatches it because the
            # worker was slow, and the old report and the decision share a tick.
            ("report", "s1", 2, 1, [3.0, 4.0], 0),
            ("reassign", "s1", 2),
        ]
        accepted = self._drive(norm, plan)
        tick = norm.tick(
            decisions=[],
            reports=[self.attempt("s1", 2, 1, c=self.summary([3.0, 4.0]))],
        )
        self.assertEqual(tick.reports[0].status, normstats.STALE)
        # The replacement worker reports a different-sized micro-batch.
        norm.submit(self.attempt("s1", 2, 2, c=self.summary([5.0, 6.0, 7.0],
                                                             padding=2)))
        result = norm.commit("s1")
        effective = [1.0, 2.0, 5.0, 6.0, 7.0]
        mean, popvar = ref_mean_popvar(effective)
        self.assertStatsClose(result.stats, "c", mean, popvar, count=5)
        self.assertEqual(result.stats["c"].mask_groups["padding"], 9)
        self.assertClose(norm.running("c").variance,
                         ref_unbiased_var(effective))

    def test_same_tick_reassignment_uses_decision_before_report(self) -> None:
        norm = self.normalizer()
        norm.announce("s1", 2)
        norm.submit(self.attempt("s1", 2, 1, c=self.summary([8.0, 9.0])))
        tick = norm.tick(
            decisions=[(normstats.REASSIGN, "s1", 1)],
            reports=[self.attempt("s1", 1, 1, c=self.summary([1.0, 2.0]))],
        )
        self.assertEqual(tick.reports[0].reason, "superseded")
        issued = tick.decisions[0].attempt_no
        norm.submit(self.attempt("s1", 1, issued, c=self.summary([10.0])))
        result = norm.commit("s1")
        mean, popvar = ref_mean_popvar([10.0, 8.0, 9.0])
        self.assertStatsClose(result.stats, "c", mean, popvar, count=3)

    def test_channel_all_padding_trajectory_compared_to_reference(self) -> None:
        norm = self.normalizer()
        rng = SplitRNG(99)
        reference_chunks = []
        for step_index in range(1, 5):
            step = f"s{step_index}"
            sizes = [rng.randint(1, 6) for _ in range(3)]
            norm.announce(step, 3)
            channel_values = []
            for slot, size in enumerate(sizes, start=1):
                valid = [rng.uniform(-5, 5) for _ in range(size)]
                norm.submit(self.attempt(
                    step, slot, 1,
                    c=self.summary(valid, padding=rng.randint(0, 4)),
                    pad=self.summary([], padding=rng.randint(0, 5))))
                channel_values.extend(valid)
            reference_chunks.append(channel_values)
            result = norm.commit(step)
            mean, popvar = ref_mean_popvar(channel_values)
            self.assertStatsClose(result.stats, "c", mean, popvar,
                                  count=len(channel_values))
            self.assertEqual(dict(result.skipped_channels), {"pad": "all_padding"})
        flat = [v for chunk in reference_chunks for v in chunk]
        self.assertClose(norm.running("c").variance, ref_unbiased_var(flat))
        self.assertEqual(norm.running("c").count, len(flat))

    def test_recovery_mid_interspersion_matches_uninterrupted_run(self) -> None:
        def run(recover_at):
            norm = self.normalizer(f"run{recover_at}.jsonl")
            states = []
            norm.announce("s1", 3)
            feed = [
                ("report", "s1", 2, 1, [2.0, 3.0], 1),
                ("reassign", "s1", 1),
                ("report", "s1", 1, 1, [100.0], 0),      # stale
                ("report", "s1", 1, 2, [4.0], 0),
                ("report", "s1", 3, 1, [], 6),           # all padding for "c"
            ]
            for index, item in enumerate(feed):
                if index == recover_at:
                    norm = normstats.Normalizer(self.log_path(f"run{recover_at}.jsonl"))
                if item[0] == "report":
                    _, step, slot, attempt_no, values, padding = item
                    norm.submit(self.attempt(step, slot, attempt_no,
                                             c=self.summary(values, padding=padding)))
                elif item[0] == "reassign":
                    norm.reassign("s1", 1)
                states.append(norm.running("c"))
            result = norm.commit("s1")
            return result, norm.running("c")

        baseline = run(-1)
        for recover_at in range(0, 6):
            with self.subTest(recover_at=recover_at):
                result, running = run(recover_at)
                self.assertEqual(result.stats["c"].count, baseline[0].stats["c"].count)
                self.assertClose(running.variance, baseline[1].variance)


class MultipleStepsTests(WorkspaceCase):
    def test_running_variances_match_single_process_across_steps(self) -> None:
        norm = self.normalizer()
        chunks = [
            [0.0, 1.0, 2.0, 3.0],
            [10.0, 12.0],
            [5.0],
            [-1.0, -2.0, -3.0],
        ]
        for index, chunk in enumerate(chunks, start=1):
            step = f"step{index}"
            # Split each chunk into two unequal micro-batches.
            mid = max(1, len(chunk) // 2)
            norm.announce(step, 2)
            norm.submit(self.attempt(step, 1, 1,
                                     c=self.summary(chunk[:mid], padding=2)))
            norm.submit(self.attempt(step, 2, 1,
                                     c=self.summary(chunk[mid:], padding=1)))
            norm.commit(step)
        flat = [v for chunk in chunks for v in chunk]
        self.assertClose(norm.running("c").variance, ref_unbiased_var(flat))
        self.assertEqual(norm.running("c").count, len(flat))

        revived = self.normalizer()
        self.assertClose(revived.running("c").variance,
                         ref_unbiased_var(flat))
        self.assertEqual(revived.closed_steps(),
                         ["step1", "step2", "step3", "step4"])


if __name__ == "__main__":
    unittest.main()
