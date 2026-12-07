"""Tests for narrow/wide codecs and heap geometry helpers."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from heap_planner.codec import (
    aligned_starts,
    align_up,
    decode_signed,
    decode_unsigned,
    encode_signed,
    encode_unsigned,
    find_free_aligned_slot,
    intervals_overlap,
    is_narrow_reachable,
    narrow_window,
    signed_range,
)
from heap_planner.model import EncodingError


class TestSignedCodec(unittest.TestCase):
    def test_signed_ranges(self):
        self.assertEqual(signed_range(8), (-128, 127))
        self.assertEqual(signed_range(16), (-32768, 32767))
        self.assertEqual(signed_range(32), (-1 << 31, (1 << 31) - 1))

    def test_endpoint_round_trips_little_endian(self):
        for bits, lo, hi in (
            (8, -128, 127),
            (16, -32768, 32767),
            (32, -(1 << 31), (1 << 31) - 1),
        ):
            for value in (lo, -1, 0, 1, hi):
                raw = encode_signed(value, bits, "little")
                self.assertEqual(len(raw), bits // 8)
                self.assertEqual(decode_signed(raw, bits, "little"), value)

    def test_big_endian(self):
        raw = encode_signed(-128, 8, "big")
        self.assertEqual(raw, b"\x80")
        raw16 = encode_signed(-1, 16, "big")
        self.assertEqual(raw16, b"\xff\xff")
        self.assertEqual(decode_signed(raw16, 16, "big"), -1)

    def test_overflow_rejected(self):
        with self.assertRaises(EncodingError):
            encode_signed(128, 8)
        with self.assertRaises(EncodingError):
            encode_signed(-129, 8)
        with self.assertRaises(EncodingError):
            encode_signed(32768, 16)
        with self.assertRaises(EncodingError):
            encode_signed(0x10000, 16)

    def test_decode_width_strict(self):
        with self.assertRaises(EncodingError):
            decode_signed(b"\x01", 16)
        with self.assertRaises(EncodingError):
            decode_signed(b"\x00\x00\x00", 16)

    def test_bool_is_not_int_offset(self):
        with self.assertRaises(EncodingError):
            encode_signed(True, 8)  # type: ignore[arg-type]


class TestWideCodec(unittest.TestCase):
    def test_wide_round_trip(self):
        for bits in (8, 16, 32, 64):
            width = bits // 8
            for value in (0, 1, 0xDEADBEEF if bits >= 32 else (1 << bits) - 1):
                raw = encode_unsigned(value, bits)
                self.assertEqual(len(raw), width)
                self.assertEqual(decode_unsigned(raw, bits), value)

    def test_wide_overflow(self):
        with self.assertRaises(EncodingError):
            encode_unsigned(-1, 64)
        with self.assertRaises(EncodingError):
            encode_unsigned(1 << 64, 64)


class TestGeometry(unittest.TestCase):
    def test_narrow_window_endpoints(self):
        lo, hi = narrow_window(0x1080, 8)
        self.assertEqual((lo, hi), (0x1000, 0x10FF))
        self.assertTrue(is_narrow_reachable(0x1000, 0x1080, 8))   # -128
        self.assertTrue(is_narrow_reachable(0x10FF, 0x1080, 8))   # +127
        self.assertFalse(is_narrow_reachable(0x1100, 0x1080, 8))  # +128
        self.assertFalse(is_narrow_reachable(0x0FFF, 0x1080, 8))  # -129

    def test_align_up(self):
        self.assertEqual(align_up(0, 8), 0)
        self.assertEqual(align_up(1, 8), 8)
        self.assertEqual(align_up(8, 8), 8)
        self.assertEqual(align_up(9, 16), 16)
        self.assertEqual(align_up(0x100F, 16), 0x1010)
        with self.assertRaises(ValueError):
            align_up(5, 6)

    def test_aligned_starts_respects_size_and_end(self):
        starts = aligned_starts(0x1000, 0x1100, 16, size=32)
        self.assertEqual(starts[0], 0x1000)
        self.assertTrue(all(a % 16 == 0 for a in starts))
        self.assertTrue(all(a + 32 <= 0x1100 for a in starts))
        # Last legal start is 0x10E0 (0x10E0 + 32 = 0x1100).
        self.assertEqual(starts[-1], 0x10E0)
        self.assertEqual(aligned_starts(0x1000, 0x1010, 16, size=32), [])

    def test_overlap_semantics_half_open(self):
        self.assertFalse(intervals_overlap(0, 8, 8, 16))   # adjacent
        self.assertTrue(intervals_overlap(0, 9, 8, 16))   # one byte overlap
        self.assertTrue(intervals_overlap(10, 20, 0, 15))

    def test_find_free_slot_avoiding_occupied(self):
        occupied = [(0x1000, 0x1020), (0x1100, 0x1140)]
        slot = find_free_aligned_slot(0x1000, 0x1200, 16, 16, occupied)
        self.assertEqual(slot, 0x1020)  # immediately after first occupied block
        slot2 = find_free_aligned_slot(
            0x1000, 0x1200, 8, 8, occupied, preferred=0x1100
        )
        self.assertEqual(slot2, 0x1140)  # closest free after preferred block
        self.assertIsNone(
            find_free_aligned_slot(0x1000, 0x1010, 16, 16, [(0x1000, 0x1010)])
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
