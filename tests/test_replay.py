"""Crash-safe replay tests: torn writes, fence-before-confirm, commit losses."""

import tempfile
import unittest
from pathlib import Path

from tape_merge import Record, Segment, plan_merge, plan_tapes
from tape_merge.replay import (
    CrashInjected,
    Replayer,
    ReplayError,
    recover,
    replay_until_quiescent,
    split_complete,
)
from tape_merge.verify import validate_plan


def seg(tape, position, pairs, size=None):
    records = tuple(Record(k, s) for k, s in pairs)
    return Segment(tape, position, len(records) if size is None else size, records)


def multi_pass_segments():
    # 8 runs over 3 tapes, one empty tape: 4 merge steps, 3 passes.
    segs = []
    positions = [0, 0, 0]
    seq = 0
    for tape, key in [(0, 1), (1, 2), (2, 3), (0, 4), (1, 5), (2, 6),
                      (0, 7), (1, 8)]:
        segs.append(seg(tape, positions[tape], [(key, seq)], size=key))
        positions[tape] += 1
        seq += 1
    return segs


class ReplayBasicTests(unittest.TestCase):
    def test_clean_replay_matches_plan(self):
        segs = multi_pass_segments()
        plan = plan_merge(segs, tape_count=4)
        self.assertEqual(plan.result, "ok")
        with tempfile.TemporaryDirectory() as td:
            result = Replayer(plan, td).run()
            self.assertEqual([r.seq for r in result.output],
                             [r.seq for r in plan.result_records])
            self.assertEqual(result.duplicate_seqs, ())
            self.assertEqual(result.resumes, 0)
            self.assertEqual(result.adopted_records, 0)
            self.assertEqual(result.discarded_bytes, 0)

    def test_single_run_needs_no_copy(self):
        segs = [seg(0, 0, [(1, 1), (2, 2)])]
        plan = plan_merge(segs, tape_count=3)
        with tempfile.TemporaryDirectory() as td:
            result = Replayer(plan, td).run()
            self.assertEqual([r.seq for r in result.output], [1, 2])
            self.assertEqual(result.bytes_written, 0)

    def test_infeasible_plan_cannot_be_replayed(self):
        segs = [seg(0, 0, [(1, 1)]), seg(1, 0, [(2, 2)]),
                seg(2, 0, [(3, 3)]), seg(3, 0, [(4, 4)])]
        plan = plan_merge(segs, tape_count=4)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ReplayError):
                Replayer(plan, td)

    def test_replay_output_survives_reload(self):
        segs = multi_pass_segments()
        plan = plan_merge(segs, tape_count=4)
        with tempfile.TemporaryDirectory() as td:
            Replayer(plan, td).run()
            again = Replayer(plan, td).run()
            self.assertEqual([r.seq for r in again.output],
                             [r.seq for r in plan.result_records])
            self.assertEqual(again.duplicate_seqs, ())

    def test_unknown_journal_version_rejected(self):
        segs = multi_pass_segments()
        plan = plan_merge(segs, tape_count=4)
        with tempfile.TemporaryDirectory() as td:
            Replayer(plan, td).run()
            journal = Path(td) / "journal.json"
            text = journal.read_text()
            journal.write_text(text.replace('"total_steps": %d' % len(plan.steps),
                                            '"total_steps": 999'))
            with self.assertRaises(ReplayError):
                recover(plan, td)


class CrashSweepTests(unittest.TestCase):
    def _sweep(self, fault_name, limit):
        segs = multi_pass_segments()
        plan = plan_merge(segs, tape_count=4)
        expected = [r.seq for r in plan.result_records]
        for n in range(1, limit + 1):
            with self.subTest(fault=fault_name, n=n), \
                    tempfile.TemporaryDirectory() as td:
                result, log = replay_until_quiescent(
                    plan, td, [{fault_name: n}])
                self.assertEqual([r.seq for r in result.output], expected,
                                 "fault %s=%d" % (fault_name, n))
                self.assertEqual(result.duplicate_seqs, (),
                                 "fault %s=%d duplicated records" % (fault_name, n))
                self.assertEqual(len(result.output), len(expected))
                self.assertTrue(any("crashed" in entry for entry in log))

    def test_crash_during_write(self):
        self._sweep("crash_at_write", 8)

    def test_crash_after_fence(self):
        self._sweep("crash_after_fence", 8)

    def test_crash_after_commit(self):
        self._sweep("crash_after_commit", 20)

    def test_crash_at_every_record_boundary(self):
        # Total records in this plan is 8, so writes 1..8 cover every record.
        segs = multi_pass_segments()
        plan = plan_merge(segs, tape_count=4)
        total = sum(len(s.records) for s in plan.input_segments)
        self.assertEqual(total, 8)
        expected = [r.seq for r in plan.result_records]
        for n in range(1, total + 1):
            with self.subTest(write=n), tempfile.TemporaryDirectory() as td:
                result, _log = replay_until_quiescent(
                    plan, td, [{"crash_at_write": n}])
                self.assertEqual([r.seq for r in result.output], expected)
                self.assertEqual(result.duplicate_seqs, ())


class RecoveryDetailTests(unittest.TestCase):
    def test_fence_before_confirm_adopts_durable_record(self):
        segs = multi_pass_segments()
        plan = plan_merge(segs, tape_count=4)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(Exception):
                Replayer(plan, td, crash_after_fence=3).run()
            resumed = Replayer(plan, td).run()
            self.assertGreaterEqual(resumed.adopted_records, 1)
            self.assertEqual(resumed.duplicate_seqs, ())

    def test_torn_tail_is_truncated(self):
        segs = multi_pass_segments()
        plan = plan_merge(segs, tape_count=4)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(Exception):
                Replayer(plan, td, crash_at_write=4).run()
            resumed = Replayer(plan, td).run()
            self.assertGreaterEqual(resumed.discarded_bytes, 1)
            self.assertEqual([r.seq for r in resumed.output],
                             [r.seq for r in plan.result_records])

    def test_durable_prefix_never_rewritten(self):
        segs = multi_pass_segments()
        plan = plan_merge(segs, tape_count=4)
        with tempfile.TemporaryDirectory() as clean_dir:
            clean = Replayer(plan, clean_dir).run()
            baseline = (int(clean.journal_final["written_total"])
                        + int(clean.journal_final["adopted_total"]))

        with tempfile.TemporaryDirectory() as td:
            first = Replayer(plan, td, crash_at_write=5)
            with self.assertRaises(CrashInjected):
                first.run()
            journal = first.journal.read()
            path = Path(td) / ("step%02d_%s.bin"
                               % (journal["step"],
                                  plan.steps[journal["step"]].output_uid))
            prefix = path.read_bytes()[:journal["out_bytes"]]
            self.assertTrue(prefix)

            result = Replayer(plan, td).run()
            self.assertEqual(result.duplicate_seqs, ())
            final = result.journal_final
            # Every record produced across all steps was written exactly once:
            # it is either a fresh write or a durable one adopted after the
            # fence-before-confirm crash.  Rewriting a confirmed record would
            # push this sum above the clean baseline.
            self.assertEqual(
                int(final["written_total"]) + int(final["adopted_total"]),
                baseline)
            produced = sum(
                len(split_complete(
                    (Path(td) / ("step%02d_%s.bin" % (s.index, s.output_uid))
                     ).read_bytes())[0])
                for s in plan.steps)
            self.assertEqual(produced, baseline)

    def test_split_complete_ignores_torn_record(self):
        records, used = split_complete(b'{"k":1,"s":1}\n{"k":2')
        self.assertEqual(len(records), 1)
        self.assertEqual(used, len(records[0]))


class ReplayStructureTests(unittest.TestCase):
    def test_step_files_match_counts(self):
        segs = multi_pass_segments()
        plan = plan_merge(segs, tape_count=4)
        with tempfile.TemporaryDirectory() as td:
            Replayer(plan, td).run()
            files = sorted(Path(td).glob("step*.bin"))
            self.assertEqual(len(files), plan.step_count)
            for step in plan.steps:
                path = Path(td) / ("step%02d_%s.bin" % (step.index, step.output_uid))
                self.assertTrue(path.exists())
                payloads, used = split_complete(path.read_bytes())
                self.assertEqual(used, path.stat().st_size)
                if step.index == plan.step_count - 1:
                    self.assertEqual(len(payloads), len(plan.result_records))
                self.assertGreaterEqual(len(payloads), 1)

    def test_final_output_equals_replayer_and_plan(self):
        plan = plan_tapes([
            [[(1, 1), (8, 2)], [(9, 3)]],
            [[(2, 4), (5, 5)]],
            [[(3, 6), (7, 7)]],
            [],
        ])
        self.assertEqual(plan.result, "ok")
        validate_plan(plan)
        with tempfile.TemporaryDirectory() as td:
            result = Replayer(plan, td).run()
            self.assertEqual([r.seq for r in result.output],
                             [r.seq for r in plan.result_records])


if __name__ == "__main__":
    unittest.main()
