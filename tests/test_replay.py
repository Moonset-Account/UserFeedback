"""Replay tests: exact read-order event logs for the three required
interleavings -- deleted rows, merge interruption, late-decoding overlap."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from columnar import NULL, MergeInterrupted, Store


class TestReplayDeletedRows(unittest.TestCase):
    def test_event_log_of_scan_with_deletes(self):
        s = Store()
        s.append_batch(["a", "b", "a", NULL, ""])   # v1; local codes a0 b1 NULL2 ""3
        s.delete(0, [1, 3])                          # v2
        e0 = s.batches[0].epochs[0].epoch_id

        cur = s.open_cursor()                        # reader 0 @ v2
        got = []
        while True:
            ref = cur.next()
            if ref is None:
                break
            got.append(cur.decode(ref))
        cur.close()

        self.assertEqual(got, ["a", "a", ""])
        self.assertEqual(s.events, [
            ("append", 0, 1),
            ("delete", 0, (1, 3), 2),
            ("open", 0, 2),
            ("code", 0, 0, 0, 0, e0),
            ("decode", 0, 0, 0, 0, "a"),
            ("skip", 0, 0, 1),                 # deleted row 1 skipped
            ("code", 0, 0, 2, 0, e0),
            ("decode", 0, 0, 2, 0, "a"),
            ("skip", 0, 0, 3),                 # deleted row 3 (NULL) skipped
            ("code", 0, 0, 4, 3, e0),
            ("decode", 0, 0, 4, 3, ""),
            ("eof", 0),
            ("close", 0),
        ])


class TestReplayMergeInterrupted(unittest.TestCase):
    def test_event_log_of_interrupted_merge_then_completion(self):
        s = Store()
        s.append_batch(["x", "y"])   # b0, v1
        s.append_batch(["y", "z"])   # b1, v2
        s.append_batch(["z", "x"])   # b2, v3

        with self.assertRaises(MergeInterrupted):
            s.merge(fail_after=1)    # only b0 rewritten, v4

        # Reader in the mixed state: b0 global, b1/b2 local.
        cur = s.open_cursor()
        mixed = []
        while True:
            ref = cur.next()
            if ref is None:
                break
            mixed.append((ref.batch_id, ref.code, cur.decode(ref)))
        cur.close()

        # Global codes: x0 y1 z2.  Local b1: y0 z1.  Local b2: z0 x1.
        self.assertEqual(mixed, [
            (0, 0, "x"), (0, 1, "y"),
            (1, 0, "y"), (1, 1, "z"),
            (2, 0, "z"), (2, 1, "x"),
        ])

        s.merge()                    # finishes b1, b2 -> v5, v6
        cur2 = s.open_cursor()
        full = []
        while True:
            ref = cur2.next()
            if ref is None:
                break
            full.append((ref.batch_id, ref.code, cur2.decode(ref)))
        cur2.close()
        # Now every batch serves global codes.
        self.assertEqual(full, [
            (0, 0, "x"), (0, 1, "y"),
            (1, 1, "y"), (1, 2, "z"),
            (2, 2, "z"), (2, 0, "x"),
        ])

        # Structural replay assertions on the event log.
        kinds = [e[0] for e in s.events]
        self.assertEqual(kinds[:5],
                         ["append", "append", "append",
                          "merge-batch", "merge-interrupted"])
        self.assertIn(("merge-batch", 0, 4), s.events)
        self.assertIn(("merge-interrupted", 4), s.events)
        self.assertIn(("merge-batch", 1, 5), s.events)
        self.assertIn(("merge-batch", 2, 6), s.events)
        # Code events during the mixed read used the right epochs:
        g0 = s.batches[0].epochs[-1].epoch_id   # b0's global epoch
        l1 = s.batches[1].epochs[0].epoch_id    # b1's local epoch
        l2 = s.batches[2].epochs[0].epoch_id    # b2's local epoch
        code_events = [e for e in s.events if e[0] == "code" and e[1] == 0]
        # reader 0 (mixed read): b0 -> global epoch, b1/b2 -> local epochs
        mixed_epochs = {e[2]: e[5] for e in code_events}
        self.assertEqual(mixed_epochs, {0: g0, 1: l1, 2: l2})


class TestReplayLateDecodeOverlap(unittest.TestCase):
    def test_event_log_of_borrow_merge_late_decode(self):
        s = Store()
        s.append_batch(["b", "a"])           # v1; local: b0 a1
        local_epoch = s.batches[0].epochs[0]
        local_id = local_epoch.epoch_id

        c1 = s.open_cursor()                 # reader 0 @ v1
        r1 = c1.next()                       # borrows local code 0 ("b")
        s.merge()                            # v2; global: a0 b1 -> codes [1, 0]
        global_id = s.batches[0].epochs[-1].epoch_id
        c2 = s.open_cursor()                 # reader 1 @ v2
        r2 = c2.next()                       # borrows global code 1 ("b")

        # Same row, different code numbers, different dictionary epochs.
        self.assertEqual((r1.code, r2.code), (0, 1))
        self.assertEqual((r1.epoch.epoch_id, r2.epoch.epoch_id), (local_id, global_id))

        # Late decode overlaps the new reader: old code keeps old meaning.
        self.assertEqual(c1.decode(r1), "b")
        self.assertEqual(c2.decode(r2), "b")

        # Reclamation: blocked while the old reader is registered...
        self.assertEqual(s.reclaim(), [])
        c1.close()
        c2.close()
        # ...then the local dictionary is provably dead and reclaimed.
        self.assertEqual(s.reclaim(), [(0, local_id)])

        # Exact read-order replay.
        kinds = [e[0] for e in s.events]
        self.assertEqual(kinds, [
            "append",
            "open",          # reader 0
            "code",          # reader 0 borrows local code
            "merge-batch",
            "merge-done",
            "open",          # reader 1
            "code",          # reader 1 borrows global code
            "decode",        # reader 0 decodes LATE, after the merge
            "decode",        # reader 1
            "close", "close",
            "reclaim",
        ])
        code_events = [e for e in s.events if e[0] == "code"]
        self.assertEqual(code_events[0][1:], (0, 0, 0, 0, local_id))
        self.assertEqual(code_events[1][1:], (1, 0, 0, 1, global_id))
        # The late decode of reader 0 is logged after the merge events.
        merge_pos = kinds.index("merge-batch")
        late_decode_pos = next(
            i for i, e in enumerate(s.events)
            if e[0] == "decode" and e[1] == 0)
        self.assertGreater(late_decode_pos, merge_pos)


if __name__ == "__main__":
    unittest.main()
