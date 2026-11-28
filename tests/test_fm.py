"""Unit tests for the last-column transform and sampled suffix ranks."""

from __future__ import annotations

import random
import unittest

from logindex.errors import IndexFormatError
from logindex.fm import FMIndex, suffix_array

ALPHABET = [0x00, 0x01, 0x02, 0x41, 0x42, 0xFF]


def naive_suffix_array(text: bytes):
    sequence = list(text) + [-1]
    return sorted(range(len(sequence)), key=lambda i: sequence[i:])


def naive_occurrences(text: bytes, pattern: bytes):
    return [i for i in range(len(text) - len(pattern) + 1) if text[i : i + len(pattern)] == pattern]


class SuffixArrayTests(unittest.TestCase):
    def test_prefix_doubling_matches_naive(self) -> None:
        rng = random.Random(2026)
        for _ in range(300):
            n = rng.randint(0, 40)
            text = bytes(rng.choice(ALPHABET) for _ in range(n))
            with self.subTest(text=text):
                self.assertEqual(suffix_array(list(text) + [-1]), naive_suffix_array(text))

    def test_empty_text(self) -> None:
        self.assertEqual(suffix_array([]), [])


class FMIndexTests(unittest.TestCase):
    def test_search_matches_brute_force(self) -> None:
        rng = random.Random(7)
        for _ in range(150):
            n = rng.randint(0, 70)
            text = bytes(rng.choice(ALPHABET) for _ in range(n))
            interval = rng.randint(1, 8)
            index = FMIndex.build(text, interval)
            for _ in range(5):
                length = rng.randint(1, 4)
                pattern = bytes(rng.choice(ALPHABET) for _ in range(length))
                expected = naive_occurrences(text, pattern)
                found = sorted(pos for pos, _ in index.positions(list(pattern)))
                with self.subTest(text=text, pattern=pattern):
                    self.assertEqual(found, expected)
                    self.assertEqual(index.count(list(pattern)), len(expected))

    def test_zero_byte_is_not_the_sentinel(self) -> None:
        text = b"\x00\x00ab\x00"
        index = FMIndex.build(text, sampling_interval=2)
        self.assertEqual(index.count([0x00]), text.count(b"\x00"))
        self.assertEqual(sorted(p for p, _ in index.positions([0x00])), [0, 1, 4])
        # A block that is nothing but zeros still indexes every suffix.
        zeros = FMIndex.build(b"\x00" * 9, sampling_interval=3)
        self.assertEqual(zeros.count([0x00]), 9)
        self.assertEqual(zeros.text_length, 9)

    def test_locate_respects_sampling_bound(self) -> None:
        text = b"ab" * 50 + b"\x00" * 5
        for interval in (1, 2, 3, 7, 16):
            index = FMIndex.build(text, interval)
            results = index.positions(list(b"ab"))
            self.assertEqual(len(results), 50)
            for position, steps in results:
                self.assertEqual(text[position : position + 2], b"ab")
                self.assertLessEqual(steps, interval - 1)

    def test_character_class_query_reports_positions_once(self) -> None:
        text = b"abcabc"
        index = FMIndex.build(text, sampling_interval=2)
        # Two positions: 'a' then {'b','b','c'} collapses to a set.
        self.assertEqual(index.count([0x61, [0x62, 0x63]]), len(naive_occurrences(text, b"ab")) + len(naive_occurrences(text, b"ac")))
        self.assertEqual(
            sorted(p for p, _ in index.positions([[0x61, 0x62], [0x62, 0x63]])),
            [0, 1, 3, 4],
        )
        # Duplicate alternatives must not duplicate results.
        self.assertEqual(
            sorted(p for p, _ in index.positions([[0x62, 0x62], 0x63])),
            [1, 4],
        )
        self.assertEqual(index.positions([[0x61], [0x63]]), [])

    def test_round_trip_via_dict(self) -> None:
        rng = random.Random(99)
        for _ in range(40):
            n = rng.randint(0, 50)
            text = bytes(rng.choice(ALPHABET) for _ in range(n))
            index = FMIndex.build(text, sampling_interval=rng.randint(1, 6))
            restored = FMIndex.from_dict(index.to_dict())
            self.assertEqual(restored.text_length, index.text_length)
            self.assertEqual(restored.sentinel_rank, index.sentinel_rank)
            self.assertEqual(restored.samples, index.samples)
            self.assertEqual(restored.counts, index.counts)
            pattern = bytes(rng.choice(ALPHABET) for _ in range(rng.randint(1, 3)))
            self.assertEqual(
                sorted(p for p, _ in restored.positions(list(pattern))),
                naive_occurrences(text, pattern),
            )

    def test_malformed_payloads_are_rejected(self) -> None:
        index = FMIndex.build(b"abcabc", sampling_interval=2)
        broken = index.to_dict()
        broken["sentinel_rank"] = 0
        with self.assertRaises(IndexFormatError):
            FMIndex.from_dict(broken)

        broken = index.to_dict()
        broken["sampling_interval"] = 0
        with self.assertRaises((IndexFormatError, ValueError)):
            FMIndex.from_dict(broken)

        broken = index.to_dict()
        broken["samples"] = [[0, 0]]
        with self.assertRaises(IndexFormatError):
            FMIndex.from_dict(broken)

        broken = index.to_dict()
        broken["samples"] = [[1, 1]]  # 1 is not a multiple of the interval 2
        with self.assertRaises(IndexFormatError):
            FMIndex.from_dict(broken)

        broken = index.to_dict()
        broken["bwt_zlib_b64"] = "not base64"
        with self.assertRaises(IndexFormatError):
            FMIndex.from_dict(broken)

    def test_empty_block(self) -> None:
        index = FMIndex.build(b"", sampling_interval=4)
        self.assertEqual(index.text_length, 0)
        self.assertEqual(index.count([0x00]), 0)
        self.assertEqual(index.positions([0x61]), [])
        self.assertEqual(FMIndex.from_dict(index.to_dict()).positions([0x61]), [])


if __name__ == "__main__":
    unittest.main()
