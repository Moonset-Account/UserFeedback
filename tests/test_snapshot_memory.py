"""Tests for gapped memory reads and the register file."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from varrestore.bitutils import Endianness  # noqa: E402
from varrestore.snapshot import MemoryChunk, MemoryMap, RegisterFile, Snapshot  # noqa: E402


class TestMemoryMap(unittest.TestCase):
    def test_full_little_endian_read(self):
        mem = MemoryMap([MemoryChunk(start=0x7FFF1020, data=bytes.fromhex("2b000000"))])
        read = mem.read(0x7FFF1020, 4, Endianness.LITTLE)
        self.assertEqual(read.value, 0x2B)
        self.assertEqual(read.known_mask, 0xFFFFFFFF)
        self.assertTrue(all(read.known_bytes))

    def test_gap_hits_only_present_byte_bits_le(self):
        # Slot at 0x50 has only the first 3 of 8 bytes.
        mem = MemoryMap().add(0x7FFF1050, "102030")
        read = mem.read(0x7FFF1050, 8, Endianness.LITTLE)
        self.assertEqual(read.value, 0x0000000000302010)
        self.assertEqual(read.known_mask, 0x0000000000FFFFFF)
        self.assertEqual(read.known_bytes, (True, True, True, False, False, False, False, False))

    def test_gap_byte_maps_to_high_bits_under_big_endian(self):
        # Two present bytes at the start of a 4-byte read; under big endian
        # they occupy the *high* 16 bits of the assembled integer.
        mem = MemoryMap().add(0x4000, b"\x12\x34")
        read = mem.read(0x4000, 4, Endianness.BIG)
        self.assertEqual(read.value, 0x12340000)
        self.assertEqual(read.known_mask, 0xFFFF0000)

    def test_single_present_byte_both_endians(self):
        mem = MemoryMap().add(0x1000, b"\xAA")
        le = mem.read(0x1000, 2, Endianness.LITTLE)
        self.assertEqual((le.value, le.known_mask), (0x00AA, 0x00FF))
        be = mem.read(0x1000, 2, Endianness.BIG)
        self.assertEqual((be.value, be.known_mask), (0xAA00, 0xFF00))

    def test_fully_missing_range(self):
        mem = MemoryMap().add(0x1000, b"\x01")
        read = mem.read(0x2000, 4, Endianness.LITTLE)
        self.assertEqual(read.value, 0)
        self.assertEqual(read.known_mask, 0)
        self.assertEqual(read.known_bytes, (False, False, False, False))

    def test_ranges_coalesce_across_chunks(self):
        mem = MemoryMap(
            [
                MemoryChunk(0x1000, b"\x01\x02"),
                MemoryChunk(0x1002, b"\x03"),
                MemoryChunk(0x2000, b"\x09"),
            ]
        )
        ranges = mem.ranges()
        self.assertEqual([(c.start, c.end) for c in ranges], [(0x1000, 0x1003), (0x2000, 0x2001)])
        self.assertEqual(len(mem), 4)

    def test_read_across_chunk_boundary_and_gap(self):
        mem = MemoryMap(
            [MemoryChunk(0x10, b"\x01\x02"), MemoryChunk(0x13, b"\x04")]
        )
        # Read 4 bytes from 0x10: addresses 0x10,0x11 present; 0x12 hole; 0x13 present.
        read = mem.read(0x10, 4, Endianness.LITTLE)
        self.assertEqual(read.known_bytes, (True, True, False, True))
        self.assertEqual(read.value, 0x04000201)  # hole byte reads as zero
        # bytes 0,1 present -> bits [0,16); byte 2 hole -> bits [16,24) absent;
        # byte 3 present -> bits [24,32).
        self.assertEqual(read.known_mask, 0xFF00FFFF)


class TestRegisterFile(unittest.TestCase):
    def test_read_and_width_masking(self):
        regs = RegisterFile(values={"rax": 0x1122334455667788}, widths={"eax": 32})
        self.assertEqual(regs.read("rax"), (0x1122334455667788, 64))
        regs.set("eax", 0x2A)
        self.assertEqual(regs.read("eax"), (0x2A, 32))
        # A value wider than its declared width is truncated to the width.
        regs.set("al", 0x15A, width=8)
        self.assertEqual(regs.read("al"), (0x5A, 8))

    def test_absent_register(self):
        regs = RegisterFile(values={"rax": 1})
        self.assertIsNone(regs.read("rbx"))
        self.assertNotIn("rbx", regs)
        self.assertIn("rax", regs)

    def test_snapshot_default_endian(self):
        snap = Snapshot(registers=RegisterFile({"rax": 1}))
        self.assertIs(snap.endianness, Endianness.LITTLE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
