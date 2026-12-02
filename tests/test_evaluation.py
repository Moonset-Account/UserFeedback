"""Tests for expression evaluation, bit slicing and placement."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from varrestore import (  # noqa: E402
    AddressBase,
    ConstExpr,
    InvalidLocationError,
    LocationEntry,
    LocationRange,
    MemExpr,
    MemoryMap,
    Piece,
    RegExpr,
    RegisterBase,
    RegisterFile,
    Snapshot,
    VariableSpec,
    restore_variable,
)
from varrestore.bitutils import Endianness  # noqa: E402
from varrestore.engine import evaluate_atomic  # noqa: E402
from varrestore.table import LocationTable  # noqa: E402


def make_snapshot(registers=None, widths=None, memory=None, endianness=Endianness.LITTLE):
    return Snapshot(
        registers=RegisterFile(values=registers or {}, widths=widths or {}),
        memory=memory or MemoryMap(),
        endianness=endianness,
    )


def restore_pieces(pieces, snapshot, bits=64, name="v", pc=0x1000, inline_path=()):
    entry = LocationEntry(
        range=LocationRange(0x1000, 0x2000),
        pieces=tuple(pieces),
        inline_path=tuple(inline_path),
    )
    spec = VariableSpec(name=name, bits=bits, entries=(entry,))
    table = LocationTable([spec])
    return restore_variable(table, snapshot, name, pc, inline_path)


class TestRegisterExpressions(unittest.TestCase):
    def test_full_register_value_and_mask(self):
        snap = make_snapshot(registers={"rax": 0x1122334455667788})
        result = restore_pieces([Piece(RegExpr("rax"))], snap, bits=64)
        self.assertEqual(result.value, 0x1122334455667788)
        self.assertEqual(result.known_mask, (1 << 64) - 1)
        self.assertEqual(result.unknown_mask, 0)
        self.assertEqual(len(result.conflicts), 0)

    def test_narrow_register_width(self):
        snap = make_snapshot(registers={"eax": 0x2A}, widths={"eax": 32})
        result = restore_pieces([Piece(RegExpr("eax"))], snap, bits=32)
        self.assertEqual(result.value, 0x2A)
        self.assertEqual(result.known_mask, 0xFFFFFFFF)

    def test_absent_register_makes_bits_unknown_not_error(self):
        snap = make_snapshot(registers={"rax": 1})
        result = restore_pieces([Piece(RegExpr("rbx"))], snap, bits=64)
        self.assertEqual(result.value, 0)
        self.assertEqual(result.known_mask, 0)
        self.assertEqual(result.unknown_mask, (1 << 64) - 1)
        self.assertTrue(any("rbx" in w for w in result.warnings))

    def test_register_bit_slice_from_high_half(self):
        snap = make_snapshot(registers={"rcx": 0xCAFEBABE00000000})
        piece = Piece(RegExpr("rcx"), var_offset=0, bit_offset=32, bit_width=16)
        result = restore_pieces([piece], snap, bits=16)
        self.assertEqual(result.value, 0xBABE)
        self.assertEqual(result.known_mask, 0xFFFF)


class TestMemoryExpressions(unittest.TestCase):
    def test_frame_base_register_plus_offset_little_endian(self):
        mem = MemoryMap().add(0x7FFF1010, "2a00000000000000")
        snap = make_snapshot(registers={"rbp": 0x7FFF1000}, memory=mem)
        piece = Piece(MemExpr(base=RegisterBase("rbp"), offset=0x10, size=8))
        result = restore_pieces([piece], snap, bits=64)
        self.assertEqual(result.value, 0x2A)
        self.assertEqual(result.known_mask, (1 << 64) - 1)

    def test_fixed_address_base(self):
        mem = MemoryMap().add(0x2000, "2b000000")
        snap = make_snapshot(memory=mem)
        piece = Piece(MemExpr(base=AddressBase(0x2000), offset=0, size=4))
        result = restore_pieces([piece], snap, bits=32)
        self.assertEqual(result.value, 0x2B)
        self.assertEqual(result.known_mask, 0xFFFFFFFF)

    def test_big_endian_snapshot_interpretation(self):
        mem = MemoryMap().add(0x3000, "0000002a")
        snap = make_snapshot(memory=mem, endianness=Endianness.BIG)
        piece = Piece(MemExpr(base=AddressBase(0x3000), offset=0, size=4))
        result = restore_pieces([piece], snap, bits=32)
        self.assertEqual(result.value, 42)
        self.assertEqual(result.known_mask, 0xFFFFFFFF)

    def test_expression_endianness_overrides_snapshot(self):
        mem = MemoryMap().add(0x3000, "0000002a")
        snap = make_snapshot(memory=mem, endianness=Endianness.LITTLE)
        piece = Piece(MemExpr(base=AddressBase(0x3000), offset=0, size=4,
                              endianness=Endianness.BIG))
        result = restore_pieces([piece], snap, bits=32)
        self.assertEqual(result.value, 42)

    def test_missing_frame_base_register_unknown_with_warning(self):
        snap = make_snapshot(registers={}, memory=MemoryMap())
        piece = Piece(MemExpr(base=RegisterBase("rbp"), offset=8, size=4))
        result = restore_pieces([piece], snap, bits=32)
        self.assertEqual(result.known_mask, 0)
        self.assertEqual(result.unknown_mask, 0xFFFFFFFF)
        self.assertTrue(any("rbp" in w for w in result.warnings))

    def test_atomic_evaluation_returns_mask(self):
        snap = make_snapshot(memory=MemoryMap().add(0x1000, "102030"))
        reading = evaluate_atomic(
            MemExpr(base=AddressBase(0x1000), offset=0, size=8), snap
        )
        self.assertEqual(reading.value, 0x302010)
        self.assertEqual(reading.known_mask, 0xFFFFFF)
        self.assertEqual(reading.width, 64)


class TestConstantExpressions(unittest.TestCase):
    def test_constant_full_width_explicit(self):
        snap = make_snapshot()
        result = restore_pieces([Piece(ConstExpr(0x1234, width=16))], snap, bits=16)
        self.assertEqual(result.value, 0x1234)
        self.assertEqual(result.known_mask, 0xFFFF)

    def test_constant_width_inferred_from_value(self):
        # Without an explicit width the source native width is the value's
        # bit length (0x1234 needs 13 bits); the un-covered variable bits stay
        # unknown rather than being assumed.
        snap = make_snapshot()
        result = restore_pieces([Piece(ConstExpr(0x1234))], snap, bits=16)
        self.assertEqual(result.value, 0x1234)
        self.assertEqual(result.known_mask, 0x1FFF)
        self.assertEqual(result.unknown_mask, 0xE000)

    def test_negative_constant_is_two_s_complement_bits(self):
        snap = make_snapshot()
        result = restore_pieces([Piece(ConstExpr(-1, width=8))], snap, bits=8)
        self.assertEqual(result.value, 0xFF)
        self.assertEqual(result.known_mask, 0xFF)

    def test_constant_slice(self):
        snap = make_snapshot()
        piece = Piece(ConstExpr(0xDEADBEEF, width=32), bit_offset=16, bit_width=16)
        result = restore_pieces([piece], snap, bits=16)
        self.assertEqual(result.value, 0xDEAD)


class TestBitPlacement(unittest.TestCase):
    def test_slice_placed_at_variable_offset(self):
        snap = make_snapshot(registers={"rcx": 0xCAFEBABE00000000})
        # 16 source bits [32,48) placed at variable bits [8,24) of a 24-bit var.
        piece = Piece(RegExpr("rcx"), var_offset=8, bit_offset=32, bit_width=16)
        result = restore_pieces([piece], snap, bits=24)
        self.assertEqual(result.value, 0xBABE << 8)
        self.assertEqual(result.known_mask, 0xFFFF << 8)
        self.assertEqual(result.unknown_mask, 0xFF)  # low 8 bits untouched

    def test_multiple_tiling_pieces_cross_register_and_stack(self):
        mem = MemoryMap().add(0x7FFF1030, "9988776655443322")
        snap = make_snapshot(registers={"rax": 0x1122334455667788, "rbp": 0x7FFF1000},
                             memory=mem)
        pieces = [
            Piece(RegExpr("rax"), var_offset=0),
            Piece(MemExpr(RegisterBase("rbp"), 0x30, 8), var_offset=64),
        ]
        result = restore_pieces(pieces, snap, bits=128)
        expected = (0x2233445566778899 << 64) | 0x1122334455667788
        self.assertEqual(result.value, expected)
        self.assertEqual(result.known_mask, (1 << 128) - 1)

    def test_piece_order_does_not_matter(self):
        snap = make_snapshot(registers={"rax": 0x1111111111111111, "rbx": 0x2222222222222222})
        low = Piece(RegExpr("rax"), var_offset=0)
        high = Piece(RegExpr("rbx"), var_offset=64)
        r1 = restore_pieces([low, high], snap, bits=128)
        r2 = restore_pieces([high, low], snap, bits=128)
        self.assertEqual(r1.value, r2.value)
        self.assertEqual(r1.known_mask, r2.known_mask)
        self.assertEqual(r1.value, (0x2222222222222222 << 64) | 0x1111111111111111)

    def test_overlapping_agreeing_sources_merge(self):
        snap = make_snapshot(registers={"r8": 0xABCDEF0123456789})
        pieces = [
            Piece(RegExpr("r8"), bit_width=8),
            Piece(ConstExpr(0x89, width=8)),
        ]
        result = restore_pieces(pieces, snap, bits=8)
        self.assertEqual(result.value, 0x89)
        self.assertEqual(result.known_mask, 0xFF)
        self.assertEqual(result.conflict_mask, 0)
        self.assertEqual(result.conflicts, ())

    def test_piece_extending_past_variable_is_invalid(self):
        snap = make_snapshot(registers={"rax": 1})
        piece = Piece(RegExpr("rax"), var_offset=4, bit_width=8)  # ends at bit 12
        with self.assertRaises(InvalidLocationError):
            restore_pieces([piece], snap, bits=8)

    def test_explicit_slice_past_source_width_is_invalid(self):
        snap = make_snapshot(registers={"al": 0x89}, widths={"al": 8})
        piece = Piece(RegExpr("al"), bit_offset=0, bit_width=16)  # source only 8
        with self.assertRaises(InvalidLocationError):
            restore_pieces([piece], snap, bits=16)

    def test_empty_entry_rejected_at_spec_construction(self):
        with self.assertRaises(ValueError):
            VariableSpec(name="v", bits=8, entries=(
                LocationEntry(range=LocationRange(0, 1), pieces=()),
            ))


if __name__ == "__main__":
    unittest.main(verbosity=2)
