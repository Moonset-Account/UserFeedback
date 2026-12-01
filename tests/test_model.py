"""Model validation tests: input contract, sizes, read-only tapes."""

import unittest

from tape_merge.model import (
    PlanError,
    Record,
    Segment,
    TapeSpec,
    normalize_tape_specs,
    stable_merge,
    validate_segments,
)


class RecordTests(unittest.TestCase):
    def test_seq_must_be_int(self):
        with self.assertRaises(PlanError):
            Record(key=1, seq="1")

    def test_bool_seq_is_rejected(self):
        with self.assertRaises(PlanError):
            Record(key=1, seq=True)

    def test_unhashable_key_is_rejected(self):
        with self.assertRaises(PlanError):
            Record(key=[1, 2], seq=1)


class SegmentTests(unittest.TestCase):
    def test_uid_defaults_to_tape_position(self):
        seg = Segment(tape=2, position=3, size=4,
                      records=(Record(1, 1), Record(2, 2)))
        self.assertEqual(seg.uid, "t2p3")

    def test_negative_size_is_rejected(self):
        with self.assertRaises(PlanError):
            Segment(tape=0, position=0, size=-1)

    def test_first_and_last_key(self):
        seg = Segment(tape=0, position=0, size=3,
                      records=(Record(1, 1), Record(5, 2), Record(9, 3)))
        self.assertEqual((seg.first_key, seg.last_key), (1, 9))

    def test_positions_must_be_dense(self):
        segs = [Segment(0, 0, 1, (Record(1, 1),)),
                Segment(0, 2, 1, (Record(2, 2),))]
        with self.assertRaises(PlanError):
            validate_segments(segs, 2)

    def test_duplicate_ref_is_rejected(self):
        segs = [Segment(0, 0, 1, (Record(1, 1),)),
                Segment(0, 0, 1, (Record(2, 2),))]
        with self.assertRaises(PlanError):
            validate_segments(segs, 2)

    def test_duplicate_record_seq_is_rejected(self):
        segs = [Segment(0, 0, 1, (Record(1, 7),)),
                Segment(1, 0, 1, (Record(2, 7),))]
        with self.assertRaises(PlanError):
            validate_segments(segs, 2)

    def test_unsorted_run_is_rejected(self):
        segs = [Segment(0, 0, 2, (Record(5, 1), Record(4, 2)))]
        with self.assertRaises(PlanError):
            validate_segments(segs, 2)

    def test_tape_out_of_range(self):
        with self.assertRaises(PlanError):
            validate_segments([Segment(3, 0, 1, (Record(1, 1),))], 2)


class TapeSpecTests(unittest.TestCase):
    def test_read_only_implies_readable(self):
        spec = TapeSpec(tape=0, readable=False, read_only=True)
        self.assertTrue(spec.readable)
        self.assertFalse(spec.writable)

    def test_normalize_marks_read_only_readable(self):
        specs = normalize_tape_specs(readable=[0], read_only=[1], tape_count=2)
        self.assertTrue(specs[1].readable)
        self.assertFalse(specs[1].writable)

    def test_normalize_rejects_bad_ids(self):
        with self.assertRaises(PlanError):
            normalize_tape_specs(readable=[5], read_only=[], tape_count=2)


class StableMergeTests(unittest.TestCase):
    def test_equal_keys_use_original_seq(self):
        left = [Record("a", 10), Record("c", 11)]
        right = [Record("a", 3), Record("b", 4)]
        merged = stable_merge([left, right])
        self.assertEqual([r.seq for r in merged], [3, 10, 4, 11])

    def test_stream_order_does_not_break_ties(self):
        a = [Record(1, 1)]
        b = [Record(1, 2)]
        self.assertEqual([r.seq for r in stable_merge([b, a])], [1, 2])


if __name__ == "__main__":
    unittest.main()
