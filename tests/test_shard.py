"""Unit tests for the record-aware shard index."""

from __future__ import annotations

import json
import os
import random
import tempfile
import unittest

from logindex import (
    IndexFormatError,
    PatternError,
    RecordLocation,
    ShardIndex,
    count_shards,
    grep_shards,
    merge_hits,
    split_records,
)
from logindex.serialize import decode_lengths, encode_lengths

ALPHABET = [0x00, 0x0A, 0x41, 0x42, 0x43, 0xFF]


def brute_force(payloads, pattern):
    hits = []
    for record, payload in enumerate(payloads):
        start = payload.find(pattern)
        while start != -1:
            hits.append(RecordLocation(record, start))
            start = payload.find(pattern, start + 1)
    return hits


class SplitRecordsTests(unittest.TestCase):
    def test_splits_and_keeps_offsets(self) -> None:
        shard = b"alpha\nbeta\n\ngamma\n"
        records = split_records(shard, b"\n")
        self.assertEqual([r.payload for r in records], [b"alpha", b"beta", b"", b"gamma", b""])
        self.assertEqual([r.start for r in records], [0, 6, 11, 12, 18])

    def test_multi_byte_and_zero_containing_delimiter(self) -> None:
        records = split_records(b"aa\x00\x00bb\x00\x00cc", b"\x00\x00")
        self.assertEqual([r.payload for r in records], [b"aa", b"bb", b"cc"])

    def test_no_delimiter_is_one_record(self) -> None:
        records = split_records(b"payload", b"\n")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].payload, b"payload")

    def test_empty_delimiter_rejected(self) -> None:
        with self.assertRaises(IndexFormatError):
            split_records(b"a", b"")


class ShardIndexTests(unittest.TestCase):
    def test_matches_brute_force_on_random_shards(self) -> None:
        rng = random.Random(20261129)
        for _ in range(120):
            count = rng.randint(0, 7)
            payloads = [
                bytes(rng.choice(ALPHABET) for _ in range(rng.randint(0, 14)))
                for _ in range(count)
            ]
            interval = rng.randint(1, 6)
            index = ShardIndex.build(payloads, sampling_interval=interval)
            for _ in range(6):
                length = rng.randint(1, 4)
                pattern = bytes(rng.choice(ALPHABET) for _ in range(length))
                expected = brute_force(payloads, pattern)
                with self.subTest(payloads=payloads, pattern=pattern):
                    self.assertEqual(index.grep(pattern), expected)
                    self.assertEqual(index.count(pattern), len(expected))
                    self.assertTrue(all(h.lf_steps <= interval - 1 for h in index.locate(pattern)))

    def test_count_and_grep_zero_byte(self) -> None:
        payloads = [b"a\x00b\x00", b"\x00\x00", b"plain"]
        index = ShardIndex.build(payloads, sampling_interval=2)
        self.assertEqual(index.count(b"\x00"), 4)
        self.assertEqual(
            index.grep(b"\x00"),
            [
                RecordLocation(0, 1),
                RecordLocation(0, 3),
                RecordLocation(1, 0),
                RecordLocation(1, 1),
            ],
        )
        self.assertEqual(index.grep(b"\x00\x00"), [RecordLocation(1, 0)])

    def test_highly_repetitive_record(self) -> None:
        repetitive = b"A" * 400 + b"KEY" + b"A" * 400 + b"KEY" + b"A" * 400
        payloads = [repetitive, b"quiet", b"KEY"]
        index = ShardIndex.build(payloads, sampling_interval=5)

        self.assertEqual(
            index.grep(b"KEY"),
            [RecordLocation(0, 400), RecordLocation(0, 803), RecordLocation(2, 0)],
        )
        self.assertEqual(index.count(b"KEY"), 3)

        # Overlapping occurrences of "AA" stay distinct and inside the record.
        expected = brute_force(payloads, b"AA")
        self.assertEqual(index.grep(b"AA"), expected)
        self.assertEqual(index.count(b"AA"), len(expected))
        # Every hit is located within the sampling interval.
        self.assertTrue(all(h.lf_steps <= index.sampling_interval - 1 for h in index.locate(b"AA")))

    def test_pattern_spanning_two_records_is_not_a_hit(self) -> None:
        first, second = b"tail-ALPHA", b"BETA-head"
        index = ShardIndex.build([first, second], sampling_interval=3)
        # Concatenation would contain "ALPHABETA" but no single record does.
        self.assertEqual(index.grep(b"ALPHABETA"), [])
        self.assertEqual(index.count(b"ALPHABETA"), 0)
        # The two halves individually are still found.
        self.assertEqual(index.grep(b"ALPHA"), [RecordLocation(0, 5)])
        self.assertEqual(index.grep(b"BETA"), [RecordLocation(1, 0)])

    def test_crossing_candidate_discarded_but_real_occurrence_kept(self) -> None:
        payloads = [b"aa-ZZ", b"YY-bb", b"cc-ZZYY-dd"]
        index = ShardIndex.build(payloads, sampling_interval=2)
        # "ZZYY" exists only inside record 2, never across 0/1.
        self.assertEqual(index.grep(b"ZZYY"), [RecordLocation(2, 3)])
        self.assertEqual(index.count(b"ZZYY"), 1)

    def test_character_class_query(self) -> None:
        payloads = [b"x1y", b"x2y", b"xzy"]
        index = ShardIndex.build(payloads, sampling_interval=2)
        # The middle position is a finite byte set.
        self.assertEqual(
            index.grep([b"x", {ord("1"), ord("2")}, b"y"]),
            [RecordLocation(0, 0), RecordLocation(1, 0)],
        )
        self.assertEqual(index.count([b"x", {ord("1"), ord("2")}, b"y"]), 2)
        # Duplicate values in the set must not double report.
        self.assertEqual(index.count([b"x", {ord("1"), ord("1")}, b"y"]), 1)
        # An empty set cannot match any byte.
        with self.assertRaises(PatternError):
            index.grep([b"x", set(), b"y"])
        with self.assertRaises(PatternError):
            index.grep([])
        with self.assertRaises(PatternError):
            index.grep(b"")

    def test_overlapping_class_report_once_on_repetitive_record(self) -> None:
        # Every byte matches the class, so without de-duplication the two
        # alternatives would report each of the 8 occurrences twice.
        index = ShardIndex.build([b"abababab"], sampling_interval=2)
        hits = index.grep([set(b"ab")])
        self.assertEqual(
            hits,
            [RecordLocation(0, offset) for offset in range(8)],
        )
        self.assertEqual(len(hits), len({(h.record, h.offset) for h in hits}))
        self.assertEqual(index.count([set(b"ab")]), 8)

    def test_interval_one_needs_no_lf_steps(self) -> None:
        index = ShardIndex.build([b"abcabc", b"abc"], sampling_interval=1)
        hits = index.locate(b"abc")
        self.assertEqual([(h.record, h.offset) for h in hits], [(0, 0), (0, 3), (1, 0)])
        self.assertEqual([h.lf_steps for h in hits], [0, 0, 0])

    def test_record_and_payload_coordinates_round_trip(self) -> None:
        payloads = [b"abc", b"", b"de\x00f", b"g"]
        index = ShardIndex.build(payloads, sampling_interval=2)
        self.assertEqual(index.starts(), [0, 3, 3, 7, 8])
        for record, payload in enumerate(payloads):
            for offset in range(len(payload)):
                position = index.to_payload_position(record, offset)
                self.assertEqual(index.to_record_location(position), RecordLocation(record, offset))
        # (record, offset) beyond the last byte is a valid boundary coordinate...
        self.assertEqual(index.to_payload_position(2, 3), 6)
        self.assertEqual(index.to_payload_position(3, 1), 8)
        # ...but mapping a raw position back picks the record that owns a byte;
        # an empty record cannot own one, so no hit can land in it.
        self.assertEqual(index.to_record_location(6), RecordLocation(2, 3))
        self.assertEqual(index.to_record_location(7), RecordLocation(3, 0))
        with self.assertRaises(IndexFormatError):
            index.to_record_location(index.total)
        with self.assertRaises(IndexFormatError):
            index.to_payload_position(9, 0)

    def test_empty_shard_and_empty_records(self) -> None:
        index = ShardIndex.build([], sampling_interval=3)
        self.assertEqual(index.record_count, 0)
        self.assertEqual(index.grep(b"a"), [])
        self.assertEqual(index.grep(b"\x00"), [])
        index = ShardIndex.build([b"", b""], sampling_interval=3)
        self.assertEqual(index.record_count, 2)
        self.assertEqual(index.total, 0)
        self.assertEqual(index.grep(b"\x00"), [])


class PersistenceTests(unittest.TestCase):
    def test_reopen_without_source(self) -> None:
        payloads = [b"first line", b"second ERROR line", b"third", b"ERROR again"]
        index = ShardIndex.build(payloads, sampling_interval=3)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "shard.idx")
            index.save(path)
            reopened = ShardIndex.load(path)
            # The source payloads are gone at this point.
            del payloads
            self.assertEqual(reopened.record_count, 4)
            self.assertEqual(
                reopened.grep(b"ERROR"),
                [RecordLocation(1, 7), RecordLocation(3, 0)],
            )
            self.assertEqual(reopened.count(b"\x00"), 0)
            self.assertEqual(reopened.checksum, index.checksum)
            self.assertTrue(all(h.lf_steps <= 2 for h in reopened.locate(b"ERROR")))

    def test_checksum_detects_foreign_shard(self) -> None:
        index = ShardIndex.build([b"abc", b"def"], sampling_interval=2)
        self.assertTrue(index.check_checksum(b"abcdef"))
        self.assertFalse(index.check_checksum(b"abxdef"))

    def test_build_from_shard_matches_split_payloads(self) -> None:
        shard = b"alpha\x00beta\ngamma\n"
        from_shard = ShardIndex.from_shard(shard, b"\n", sampling_interval=2)
        payloads = [b"alpha\x00beta", b"gamma", b""]
        manual = ShardIndex.build(payloads, sampling_interval=2, delimiter=b"\n")
        self.assertEqual(from_shard.lengths(), manual.lengths())
        self.assertEqual(from_shard.checksum, manual.checksum)
        self.assertTrue(from_shard.check_checksum(b"alpha\x00betagamma"))
        for pattern in (b"a", b"\x00b", b"gamma", b"betag"):
            self.assertEqual(from_shard.grep(pattern), manual.grep(pattern))

    def test_malformed_file_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "broken.idx")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"format": "logindex-fm", "version": 1}, handle)
            with self.assertRaises(IndexFormatError):
                ShardIndex.load(path)

            with open(path, "w", encoding="utf-8") as handle:
                handle.write("not json")
            with self.assertRaises(IndexFormatError):
                ShardIndex.load(path)

            missing = os.path.join(tmp, "missing.idx")
            with self.assertRaises(IndexFormatError):
                ShardIndex.load(missing)

    def test_tampered_length_table_rejected(self) -> None:
        index = ShardIndex.build([b"abc", b"def"], sampling_interval=2)
        data = index.to_dict()
        data["lengths_b64"] = encode_lengths([3, 4])  # total no longer matches
        with self.assertRaises(IndexFormatError):
            ShardIndex.from_dict(data)

    def test_length_gap_encoding_round_trip(self) -> None:
        for lengths in ([], [0], [0, 0], [5, 5, 5], [0, 9, 1, 0, 17]):
            self.assertEqual(decode_lengths(encode_lengths(lengths)), list(lengths))


class MultiShardMergeTests(unittest.TestCase):
    def test_merge_is_stable_and_ordered_by_record_then_offset(self) -> None:
        shard_a = ShardIndex.build([b"aa", b"baa"], sampling_interval=2)
        shard_b = ShardIndex.build([b"aa", b"z"], sampling_interval=2)
        merged = grep_shards([("b", shard_b), ("a", shard_a)], b"aa")
        # Ordered by (record, offset); ties keep the input shard order.
        self.assertEqual(
            merged,
            [
                ("b", 0, 0),
                ("a", 0, 0),
                ("a", 1, 1),
            ],
        )
        self.assertEqual(count_shards([("a", shard_a), ("b", shard_b)], b"aa"), 3)

    def test_merge_deduplicates_only_within_a_shard(self) -> None:
        merged = merge_hits(
            [
                ("s1", [RecordLocation(0, 1), RecordLocation(0, 1), RecordLocation(1, 0)]),
                ("s2", [RecordLocation(0, 1)]),
            ]
        )
        self.assertEqual(merged, [("s1", 0, 1), ("s2", 0, 1), ("s1", 1, 0)])

    def test_merge_empty(self) -> None:
        self.assertEqual(merge_hits([]), [])
        self.assertEqual(merge_hits([("s", [])]), [])


if __name__ == "__main__":
    unittest.main()
