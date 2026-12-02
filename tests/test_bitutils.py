"""Tests for LSB-first bit helpers and target-endian byte folding."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from varrestore.bitutils import (  # noqa: E402
    Endianness,
    as_int,
    assemble_bytes,
    bit_mask,
    byte_known_mask,
    extract_bits,
    parse_hex_bytes,
    shift_mask,
)


class TestEndianness(unittest.TestCase):
    def test_parse_accepts_enum_and_names(self):
        self.assertIs(Endianness.parse("little"), Endianness.LITTLE)
        self.assertIs(Endianness.parse("BIG"), Endianness.BIG)
        self.assertIs(Endianness.parse(Endianness.BIG), Endianness.BIG)
        self.assertIs(Endianness.parse(None), Endianness.LITTLE)
        self.assertIs(Endianness.parse(None, Endianness.BIG), Endianness.BIG)

    def test_parse_rejects_unknown(self):
        with self.assertRaises(ValueError):
            Endianness.parse("middle")


class TestIntegerParsing(unittest.TestCase):
    def test_as_int_forms(self):
        self.assertEqual(as_int(42), 42)
        self.assertEqual(as_int("0x2A"), 42)
        self.assertEqual(as_int("2a"), 42)  # fallback hex for bare hex digits
        self.assertEqual(as_int("16"), 16)  # plain decimal stays decimal
        self.assertEqual(as_int("0o10"), 8)
        self.assertEqual(as_int("0b101"), 5)

    def test_as_int_rejects_garbage(self):
        with self.assertRaises(ValueError):
            as_int("not-an-int")
        with self.assertRaises(TypeError):
            as_int(["1"])  # type: ignore[arg-type]


class TestBitMasks(unittest.TestCase):
    def test_bit_mask(self):
        self.assertEqual(bit_mask(0), 0)
        self.assertEqual(bit_mask(8), 0xFF)
        self.assertEqual(bit_mask(16), 0xFFFF)
        self.assertEqual(bit_mask(64), (1 << 64) - 1)

    def test_extract_bits_lsb_numbering(self):
        # rcx-like value: bits [32,48) hold 0xBABE
        value = 0xCAFEBABE00000000
        self.assertEqual(extract_bits(value, 32, 16), 0xBABE)
        # low byte of 0xABCDEF0123456789 is 0x89
        self.assertEqual(extract_bits(0xABCDEF0123456789, 0, 8), 0x89)
        # bit 4 of 0x89 is 0; bit 4 of 0x99 is 1
        self.assertEqual(extract_bits(0x89, 4, 1), 0)
        self.assertEqual(extract_bits(0x99, 4, 1), 1)
        self.assertEqual(extract_bits(0x1234, 0, 0), 0)

    def test_shift_mask_window(self):
        # source mask all 64 bits; window [32,48) -> low 16 bits of result set
        self.assertEqual(shift_mask((1 << 64) - 1, 32, 16), 0xFFFF)
        # sparse mask: only source bit 4 known -> after offset 0 width 8
        self.assertEqual(shift_mask(1 << 4, 0, 8), 1 << 4)
        # window starting at bit 4 maps source bit 4 to result bit 0
        self.assertEqual(shift_mask(1 << 4, 4, 1), 1)


class TestEndianAssembly(unittest.TestCase):
    def test_little_endian_bytes(self):
        self.assertEqual(assemble_bytes(b"\x2a\x00", Endianness.LITTLE), 0x002A)
        self.assertEqual(assemble_bytes(b"\x12\x34", Endianness.LITTLE), 0x3412)
        self.assertEqual(
            assemble_bytes(bytes.fromhex("9988776655443322"), Endianness.LITTLE),
            0x2233445566778899,
        )

    def test_big_endian_bytes(self):
        self.assertEqual(assemble_bytes(b"\x00\x2a", Endianness.BIG), 0x002A)
        self.assertEqual(assemble_bytes(b"\x12\x34", Endianness.BIG), 0x1234)
        self.assertEqual(
            assemble_bytes(bytes.fromhex("000000000000002a"), Endianness.BIG), 0x2A
        )

    def test_byte_known_mask_little(self):
        # 4-byte read, first two linear bytes present -> integer bits [0,16)
        mask = byte_known_mask([True, True, False, False], 4, Endianness.LITTLE)
        self.assertEqual(mask, 0x0000FFFF)

    def test_byte_known_mask_big(self):
        # Same present linear bytes under big-endian land at integer bits [16,32)
        mask = byte_known_mask([True, True, False, False], 4, Endianness.BIG)
        self.assertEqual(mask, 0xFFFF0000)

    def test_parse_hex_bytes(self):
        self.assertEqual(parse_hex_bytes("2b 00 00 00"), b"\x2b\x00\x00\x00")
        self.assertEqual(parse_hex_bytes("0xDEADBEEF"), bytes.fromhex("DEADBEEF"))
        self.assertEqual(parse_hex_bytes([0x10, 0x20]), b"\x10\x20")
        self.assertEqual(parse_hex_bytes(b"\x01\x02"), b"\x01\x02")


if __name__ == "__main__":
    unittest.main(verbosity=2)
