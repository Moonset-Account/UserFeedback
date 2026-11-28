"""Tests for merge semantics: new codes for late readers, old meanings for
old readers and borrowed codes, interruption, and versioned deletes."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from columnar import NULL, MergeInterrupted, Store


def read_all(cursor):
    """Drain a cursor, decoding immediately; returns [(batch, row, code, value)]."""
    out = []
    while True:
        ref = cursor.next()
        if ref is None:
            return out
        out.append((ref.batch_id, ref.row, ref.code, cursor.decode(ref)))


class TestMerge(unittest.TestCase):
    def test_global_dedup_and_late_reader_uses_new_codes(self):
        s = Store()
        s.append_batch(["b", "a"])   # local: b->0, a->1
        s.append_batch(["a", "c"])   # local: a->0, c->1
        s.merge()                    # global: a->0, b->1, c->2

        with s.open_cursor() as cur:
            rows = read_all(cur)
        codes = {(b, v): c for (b, _r, c, v) in rows}
        # Same logical value -> one global code, across batches.
        self.assertEqual(codes[(0, "a")], codes[(1, "a")])
        self.assertEqual(codes[(0, "a")], 0)
        self.assertEqual(codes[(0, "b")], 1)
        self.assertEqual(codes[(1, "c")], 2)

    def test_old_reader_keeps_old_code_meaning(self):
        s = Store()
        s.append_batch(["b", "a"])   # local: b->0, a->1
        old = s.open_cursor()        # pins v1 (local dictionary)
        s.merge()                    # global: a->0, b->1
        rows = read_all(old)
        old.close()
        # The old reader still sees local codes: "b" is 0, "a" is 1.
        self.assertEqual([(c, v) for (_b, _r, c, v) in rows],
                         [(0, "b"), (1, "a")])

    def test_merge_preserves_decoded_view_for_every_row(self):
        s = Store()
        s.append_batch(["x", NULL, "", "x"])
        s.append_batch(["", "y", NULL])
        before = [v for *_x, v in read_all(s.open_cursor())]
        s.merge()
        after = [v for *_x, v in read_all(s.open_cursor())]
        self.assertEqual(before, after)
        self.assertEqual(before, ["x", NULL, "", "x", "", "y", NULL])

    def test_interrupted_merge_leaves_consistent_mixed_state(self):
        s = Store()
        s.append_batch(["x", "y"])
        s.append_batch(["y", "z"])
        s.append_batch(["z", "x"])
        with self.assertRaises(MergeInterrupted) as cm:
            s.merge(fail_after=1)
        self.assertEqual(cm.exception.rewritten, [0])

        # Batch 0 is on the global dictionary; batches 1, 2 still local.
        self.assertEqual(len(s.batches[0].epochs), 2)
        self.assertEqual(len(s.batches[1].epochs), 1)
        self.assertEqual(len(s.batches[2].epochs), 1)

        # A reader in the mixed state decodes every row correctly.
        with s.open_cursor() as cur:
            values = [v for *_x, v in read_all(cur)]
        self.assertEqual(values, ["x", "y", "y", "z", "z", "x"])

        # A second merge finishes the job; everything is global now.
        s.merge()
        for b in s.batches:
            self.assertIs(type(b.current().dictionary).__name__, "GlobalDictionary")
        with s.open_cursor() as cur:
            values = [v for *_x, v in read_all(cur)]
        self.assertEqual(values, ["x", "y", "y", "z", "z", "x"])

    def test_merge_is_idempotent_for_already_global_batches(self):
        s = Store()
        s.append_batch(["a", "b"])
        s.merge()
        epochs_before = len(s.batches[0].epochs)
        s.merge()  # nothing new to rewrite
        self.assertEqual(len(s.batches[0].epochs), epochs_before)

    def test_deletes_are_versioned(self):
        s = Store()
        s.append_batch(["a", "b", "c"])   # v1
        old = s.open_cursor()             # pins v1
        s.delete(0, [1])                  # v2
        new = s.open_cursor()             # pins v2

        old_values = [v for *_x, v in read_all(old)]
        new_values = [v for *_x, v in read_all(new)]
        old.close()
        new.close()
        # Old reader still sees the row deleted after it opened.
        self.assertEqual(old_values, ["a", "b", "c"])
        self.assertEqual(new_values, ["a", "c"])

    def test_null_and_empty_survive_merge_as_distinct(self):
        s = Store()
        s.append_batch([NULL, "", NULL])
        s.merge()
        with s.open_cursor() as cur:
            rows = read_all(cur)
        values = [v for *_x, v in rows]
        self.assertEqual(values, [NULL, "", NULL])
        codes = [c for _b, _r, c, _v in rows]
        self.assertNotEqual(codes[0], codes[1])   # NULL code != "" code
        self.assertEqual(codes[0], codes[2])      # same NULL -> same code


if __name__ == "__main__":
    unittest.main()
