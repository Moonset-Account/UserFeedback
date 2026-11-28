"""Tests for the cursor layer: iteration, snapshot isolation, borrowing."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from columnar import NULL, Store


class TestCursorIteration(unittest.TestCase):
    def test_iterates_batches_in_order_skipping_deleted(self):
        s = Store()
        s.append_batch(["a", "b"])
        s.append_batch(["c", "d", "e"])
        s.delete(1, [1])
        with s.open_cursor() as cur:
            got = []
            while True:
                ref = cur.next()
                if ref is None:
                    break
                got.append((ref.batch_id, ref.row, cur.decode(ref)))
        self.assertEqual(got, [(0, 0, "a"), (0, 1, "b"), (1, 0, "c"), (1, 2, "e")])

    def test_snapshot_excludes_later_batches(self):
        s = Store()
        s.append_batch(["a"])
        cur = s.open_cursor()
        s.append_batch(["b"])   # appended after the cursor opened
        seen = []
        while True:
            ref = cur.next()
            if ref is None:
                break
            seen.append(cur.decode(ref))
        cur.close()
        self.assertEqual(seen, ["a"])
        with s.open_cursor() as cur2:
            seen2 = []
            while True:
                ref = cur2.next()
                if ref is None:
                    break
                seen2.append(cur2.decode(ref))
        self.assertEqual(seen2, ["a", "b"])

    def test_next_after_close_raises(self):
        s = Store()
        s.append_batch(["a"])
        cur = s.open_cursor()
        cur.close()
        with self.assertRaises(RuntimeError):
            cur.next()

    def test_close_is_idempotent_and_unregisters_reader(self):
        s = Store()
        s.append_batch(["a"])
        cur = s.open_cursor()
        self.assertEqual(len(s.readers), 1)
        cur.close()
        cur.close()
        self.assertEqual(len(s.readers), 0)


class TestBorrowing(unittest.TestCase):
    def test_code_first_decode_later(self):
        s = Store()
        s.append_batch(["x", "y"])
        with s.open_cursor() as cur:
            r1 = cur.next()
            r2 = cur.next()
            self.assertEqual(cur.outstanding, 2)
            # Decode in reverse order; codes were handed out first.
            self.assertEqual(cur.decode(r2), "y")
            self.assertEqual(cur.decode(r1), "x")
            self.assertEqual(cur.outstanding, 0)

    def test_decode_twice_raises(self):
        s = Store()
        s.append_batch(["x"])
        with s.open_cursor() as cur:
            ref = cur.next()
            cur.decode(ref)
            with self.assertRaises(RuntimeError):
                cur.decode(ref)

    def test_decode_with_wrong_cursor_raises(self):
        s = Store()
        s.append_batch(["x", "y"])
        c1 = s.open_cursor()
        c2 = s.open_cursor()
        ref = c1.next()
        with self.assertRaises(RuntimeError):
            c2.decode(ref)
        c1.decode(ref)  # originating cursor still works
        c1.close()
        c2.close()

    def test_release_frees_borrow_without_decode(self):
        s = Store()
        s.append_batch(["x"])
        with s.open_cursor() as cur:
            ref = cur.next()
            epoch = ref.epoch
            cur.release(ref)
            self.assertEqual(epoch.borrowed, 0)
            self.assertEqual(cur.outstanding, 0)
            with self.assertRaises(RuntimeError):
                cur.decode(ref)

    def test_decode_after_close_still_works(self):
        s = Store()
        s.append_batch(["x"])
        cur = s.open_cursor()
        ref = cur.next()
        cur.close()
        # Borrowed code keeps its meaning even after the reader is gone.
        self.assertEqual(cur.decode(ref), "x")

    def test_null_and_empty_decode_distinctly(self):
        s = Store()
        s.append_batch([NULL, ""])
        with s.open_cursor() as cur:
            r_null = cur.next()
            r_empty = cur.next()
            self.assertIs(cur.decode(r_null), NULL)
            self.assertEqual(cur.decode(r_empty), "")


if __name__ == "__main__":
    unittest.main()
