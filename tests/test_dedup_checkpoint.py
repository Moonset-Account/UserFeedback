"""Idempotency tests: shard redelivery and checkpoint recovery must never
announce/publish a frame twice, and the recovered run must be identical to an
uninterrupted run cross-checked by enumeration.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

from online_forced_align import (  # noqa: E402
    CheckpointError,
    OnlineForcedAligner,
)
from oracle_ref import full_enumeration  # noqa: E402

TOKENS = ["早", "早"]
BLANK = "<B>"
LABELS = ["<B>", "早"]
FRAMES = [
    [0, 5],
    [0, 4],
    [3, 3],
    [4, 2],
    [1, 6],
    [2, 1],
]
SHARDS = [FRAMES[0:2], FRAMES[2:4], FRAMES[4:6]]
STARTS = [0, 2, 4]
SHARD_IDS = ["shard-0", "shard-1", "shard-2"]


def build_uninterrupted():
    aligner = OnlineForcedAligner(TOKENS, BLANK, 6, labels=LABELS)
    pubs = []
    for batch, start, sid in zip(SHARDS, STARTS, SHARD_IDS):
        pubs.append(aligner.feed_frames(batch, start=start, shard_id=sid))
    return aligner, pubs


def assert_events_partition_prefix(testcase, aligner):
    """Event ranges must be disjoint, contiguous and cover exactly the locked
    prefix; every frame attribution appears at most once."""
    events = aligner.events
    cursor = 0
    seen_frames = set()
    for event in events:
        testcase.assertEqual(event.from_frame, cursor)
        testcase.assertLess(event.from_frame, event.to_frame)
        frames_in_event = [a.frame for a in event.assignments]
        testcase.assertEqual(frames_in_event, list(range(cursor, event.to_frame)))
        for frame in frames_in_event:
            testcase.assertNotIn(frame, seen_frames)
            seen_frames.add(frame)
        cursor = event.to_frame
    testcase.assertEqual(cursor, aligner.announced_frames())
    published = aligner.published_assignments()  # raises on duplicate keys
    testcase.assertEqual(set(published), seen_frames)
    return cursor


class TestShardRedelivery(unittest.TestCase):
    def test_known_shard_id_redelivery_is_noop(self):
        aligner, _ = build_uninterrupted()
        events_before = [e.to_dict() for e in aligner.events]
        announced_before = aligner.announced_frames()

        # Redeliver shard-1 (already processed) with the same shard id.
        pub = aligner.feed_frames(SHARDS[1], start=STARTS[1], shard_id=SHARD_IDS[1])
        self.assertTrue(pub.duplicate)
        self.assertEqual(len(aligner.events), len(events_before))
        self.assertEqual([e.to_dict() for e in aligner.events], events_before)
        self.assertEqual(aligner.announced_frames(), announced_before)

        # Redeliver shard-0 by global indices only (no shard id): index dedup.
        pub2 = aligner.feed_frames(SHARDS[0], start=STARTS[0])
        self.assertTrue(pub2.duplicate)
        self.assertEqual(len(aligner.events), len(events_before))
        assert_events_partition_prefix(self, aligner)

    def test_overlapping_index_redelivery_skips_known_frames(self):
        aligner = OnlineForcedAligner(TOKENS, BLANK, 6, labels=LABELS)
        aligner.feed_frames(SHARDS[0], start=0, shard_id="s0")
        # Resend frames 1..2 as a overlapping "shard": frame 1 known,
        # frame 2 new.  No frame may be processed twice.
        pub = aligner.feed_frames([FRAMES[1], FRAMES[2]], start=1, shard_id="overlap")
        self.assertTrue(pub.duplicate)
        self.assertEqual(aligner.contiguous_prefix(), 3)
        self.assertEqual(set(aligner._rows), {0, 1, 2})
        assert_events_partition_prefix(self, aligner)


class TestCheckpointRecovery(unittest.TestCase):
    def test_checkpoint_dict_roundtrip_then_resend_and_resume(self):
        # Run shards 0 and 1, then checkpoint (both are durable).
        aligner = OnlineForcedAligner(TOKENS, BLANK, 6, labels=LABELS)
        aligner.feed_frames(SHARDS[0], start=0, shard_id=SHARD_IDS[0])
        pub_s1 = aligner.feed_frames(SHARDS[1], start=2, shard_id=SHARD_IDS[1])
        checkpoint = aligner.checkpoint()
        events_at_cp = [e.to_dict() for e in aligner.events]
        announced_at_cp = aligner.announced_frames()

        # Serialize through JSON exactly like a real checkpoint store.
        restored = OnlineForcedAligner.restore_json(json.dumps(checkpoint))
        self.assertEqual(restored.announced_frames(), announced_at_cp)
        self.assertEqual([e.to_dict() for e in restored.events], events_at_cp)
        current = restored.current_publication()
        self.assertEqual(current.committed_frames, pub_s1.committed_frames)
        self.assertEqual(current.locked_states, pub_s1.locked_states)
        self.assertEqual(current.candidate_states, pub_s1.candidate_states)

        # The last durable shard is redelivered after recovery -> no-op.
        redelivered = restored.feed_frames(
            SHARDS[1], start=STARTS[1], shard_id=SHARD_IDS[1]
        )
        self.assertTrue(redelivered.duplicate)
        self.assertEqual([e.to_dict() for e in restored.events], events_at_cp)

        # Resume with shard 2.
        pub_s2 = restored.feed_frames(
            SHARDS[2], start=STARTS[2], shard_id=SHARD_IDS[2]
        )
        self.assertEqual(pub_s2.received_prefix, 6)
        assert_events_partition_prefix(self, restored)

        # Compare against the uninterrupted reference run.
        reference, ref_pubs = build_uninterrupted()
        self.assertEqual(
            [e.to_dict() for e in restored.events],
            [e.to_dict() for e in reference.events],
        )
        self.assertEqual(restored.announced_frames(),
                         reference.announced_frames())
        final_restored = restored.finish()
        final_reference = reference.finish()
        self.assertEqual(final_restored.best_score, final_reference.best_score)
        self.assertEqual(final_restored.best_path, final_reference.best_path)
        self.assertEqual(final_restored.terminal_scores,
                         final_reference.terminal_scores)
        self.assertEqual(final_restored.winning_terminals,
                         final_reference.winning_terminals)
        self.assertEqual(final_restored.optimal_path_count,
                         final_reference.optimal_path_count)
        self.assertEqual(
            [tp.frame for tp in final_restored.tie_points],
            [tp.frame for tp in final_reference.tie_points],
        )

        # And the recovered final answer matches whole-segment enumeration.
        best, top, winners, common, _fs, _st = full_enumeration(
            TOKENS, BLANK, LABELS, FRAMES
        )
        self.assertEqual(final_restored.best_score, best)
        self.assertEqual(final_restored.optimal_path_count, len(top))
        self.assertEqual(final_restored.committed_frames, common)
        self.assertEqual(final_restored.winning_terminals, winners)

    def test_recovery_before_last_shard_then_redeliver_in_flight_shard(self):
        # Checkpoint after shard 0 only; shard 1 was sent but its effect is
        # not in the checkpoint.  Recovery must accept the resent shard once.
        aligner = OnlineForcedAligner(TOKENS, BLANK, 6, labels=LABELS)
        aligner.feed_frames(SHARDS[0], start=0, shard_id=SHARD_IDS[0])
        checkpoint = aligner.checkpoint()

        restored = OnlineForcedAligner.restore(checkpoint)
        self.assertEqual(restored.contiguous_prefix(), 2)
        # Resend in-flight shard 1 (new shard id on the recovered instance
        # is fine; indices drive dedup too).
        pub1 = restored.feed_frames(
            SHARDS[1], start=2, shard_id=SHARD_IDS[1]
        )
        self.assertFalse(pub1.duplicate)
        self.assertEqual(restored.contiguous_prefix(), 4)
        pub2 = restored.feed_frames(
            SHARDS[2], start=4, shard_id=SHARD_IDS[2]
        )
        self.assertEqual(pub2.received_prefix, 6)
        assert_events_partition_prefix(self, restored)

        reference, _ = build_uninterrupted()
        self.assertEqual(
            [e.to_dict() for e in restored.events],
            [e.to_dict() for e in reference.events],
        )
        final = restored.finish()
        ref_final = reference.finish()
        self.assertEqual(final.best_score, ref_final.best_score)
        self.assertEqual(final.best_path, ref_final.best_path)

        # Re-deliver every shard after completion: still no duplicate events.
        for batch, start, sid in zip(SHARDS, STARTS, SHARD_IDS):
            pub = restored.feed_frames(batch, start=start, shard_id=sid)
            self.assertTrue(pub.duplicate)
        self.assertEqual(
            [e.to_dict() for e in restored.events],
            [e.to_dict() for e in reference.events],
        )
        assert_events_partition_prefix(self, restored)

    def test_checkpoint_file_roundtrip(self):
        aligner, _ = build_uninterrupted()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.json"
            aligner.write_checkpoint(path)
            self.assertTrue(path.exists())
            restored = OnlineForcedAligner.read_checkpoint(path)
            self.assertEqual(restored.checkpoint(), aligner.checkpoint())
            final = restored.finish()
            self.assertEqual(final.best_score, 24)

    def test_restore_rejects_unknown_format(self):
        with self.assertRaises(CheckpointError):
            OnlineForcedAligner.restore({"format": "something-else", "version": 1})
        with self.assertRaises(CheckpointError):
            OnlineForcedAligner.restore_json("not json")

    def test_checkpoint_is_json_safe_with_int_labels(self):
        aligner = OnlineForcedAligner([0, 0], -1, 4, labels=[-1, 0])
        aligner.feed_frames([[3, 5], [3, 3], [4, 2], [2, 6]], start=0)
        text = aligner.checkpoint_json()
        payload = json.loads(text)
        restored = OnlineForcedAligner.restore(payload)
        self.assertEqual(restored.checkpoint(), payload)


if __name__ == "__main__":
    unittest.main(verbosity=2)
