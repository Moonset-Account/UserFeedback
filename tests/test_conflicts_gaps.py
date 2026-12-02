"""Tests for conflict marking (both sides preserved) and gap propagation."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from varrestore import (  # noqa: E402
    AddressBase,
    ConstExpr,
    LocationEntry,
    LocationRange,
    MemoryMap,
    MemExpr,
    Piece,
    RegExpr,
    RegisterFile,
    Snapshot,
    VariableSpec,
    BitState,
    restore_variable,
)
from varrestore.bitutils import Endianness  # noqa: E402
from varrestore.table import LocationTable  # noqa: E402


def restore_pieces(pieces, snapshot, bits, name="v"):
    entry = LocationEntry(LocationRange(0x1000, 0x2000), tuple(pieces))
    table = LocationTable([VariableSpec(name=name, bits=bits, entries=(entry,))])
    return restore_variable(table, snapshot, name, 0x1000)


class TestConflictReporting(unittest.TestCase):
    def test_single_bit_contradiction_marks_both_sources(self):
        snap = Snapshot(registers=RegisterFile({"r8": 0xABCDEF0123456789}))
        pieces = [
            Piece(RegExpr("r8"), bit_width=8),            # low byte 0x89
            Piece(ConstExpr(0x99, width=8)),              # 0x99
        ]
        result = restore_pieces(pieces, snap, bits=8)

        # 0x89 ^ 0x99 == 0x10 -> exactly bit 4 conflicts.
        self.assertEqual(result.conflict_mask, 0x10)
        self.assertEqual(result.conflicting_bits(), [4])
        self.assertEqual(len(result.conflicts), 1)
        conflict = result.conflicts[0]
        self.assertEqual(conflict.bit, 4)
        self.assertEqual(conflict.values, (0, 1))
        self.assertEqual(len(conflict.options), 2)

        opt_reg, opt_const = conflict.options
        # Side 1: the register source asserts bit 4 = 0.
        self.assertEqual(opt_reg.value, 0)
        self.assertEqual(opt_reg.source.kind, "register")
        self.assertEqual(opt_reg.source.register, "r8")
        self.assertEqual(opt_reg.source.piece_index, 0)
        # Side 2: the constant source asserts bit 4 = 1.
        self.assertEqual(opt_const.value, 1)
        self.assertEqual(opt_const.source.kind, "constant")
        self.assertEqual(opt_const.source.piece_index, 1)

        # The conflicting bit is NOT silently chosen: it is excluded from the
        # authoritative known mask and left as a placeholder zero in value.
        self.assertEqual(result.known_mask, 0xEF)
        self.assertEqual(result.value, 0x89)
        self.assertEqual(result.covered_mask, 0xFF)
        self.assertEqual(result.unknown_mask, 0)
        self.assertIs(result.bit_state(4), BitState.CONFLICT)
        self.assertIs(result.bit_state(0), BitState.CONSISTENT)
        self.assertEqual(result.conflict_at(4), conflict)
        self.assertIsNone(result.conflict_at(0))

        # Tuple unpacking exposes the canonical (value, known_mask) pair.
        value, known_mask = result
        self.assertEqual((value, known_mask), (result.value, result.known_mask))

    def test_conflict_does_not_raise_and_serializes(self):
        import json

        snap = Snapshot(registers=RegisterFile({"r": 0xFF}, widths={"r": 8}))
        pieces = [Piece(RegExpr("r")), Piece(ConstExpr(0x00, width=8))]
        result = restore_pieces(pieces, snap, bits=8)
        self.assertEqual(result.conflict_mask, 0xFF)
        self.assertEqual(len(result.conflicts), 8)
        payload = json.dumps(result.to_dict())
        self.assertIn("register", payload)
        self.assertIn("constant", payload)
        data = result.to_dict()
        self.assertEqual(data["conflicts"][0]["values"], [1, 0])


class TestGapPropagation(unittest.TestCase):
    def test_hole_in_memory_only_invalidates_hit_bits(self):
        # 64-bit stack slot with 3 present bytes and a 5-byte hole.
        mem = MemoryMap().add(0x7FFF1050, "102030")
        snap = Snapshot(memory=mem)
        piece = Piece(MemExpr(base=AddressBase(0x7FFF1050), offset=0, size=8))
        result = restore_pieces([piece], snap, bits=64)
        self.assertEqual(result.value, 0x302010)
        self.assertEqual(result.known_mask, 0x00FFFFFF)
        self.assertEqual(result.unknown_mask, 0xFFFFFFFFFF000000)
        # The hit bits are exactly the bits of the three present bytes.
        for bit in range(24):
            self.assertIs(result.bit_state(bit), BitState.CONSISTENT)
        for bit in range(24, 64):
            self.assertIs(result.bit_state(bit), BitState.UNKNOWN)

    def test_slice_inside_present_bytes_is_fully_known(self):
        mem = MemoryMap().add(0x7FFF1050, "102030")
        snap = Snapshot(memory=mem)
        from varrestore.model import AddressBase
        piece = Piece(MemExpr(AddressBase(0x7FFF1050), 0, 8),
                      bit_offset=0, bit_width=16)
        result = restore_pieces([piece], snap, bits=16)
        self.assertEqual(result.value, 0x2010)  # LE bytes 0x10, 0x20
        self.assertEqual(result.known_mask, 0xFFFF)
        self.assertEqual(result.unknown_mask, 0)

    def test_big_endian_gap_hits_correct_bit_group(self):
        # One present byte at the start of a 2-byte big-endian read; the present
        # byte maps to source bits [8,16). Slicing those 8 bits yields 0xAA.
        mem = MemoryMap().add(0x1000, b"\xAA")
        snap = Snapshot(memory=mem, endianness=Endianness.BIG)
        from varrestore.model import AddressBase
        piece = Piece(MemExpr(AddressBase(0x1000), 0, 2,
                              endianness=Endianness.BIG),
                      bit_offset=8, bit_width=8)
        result = restore_pieces([piece], snap, bits=8)
        self.assertEqual(result.value, 0xAA)
        self.assertEqual(result.known_mask, 0xFF)
        self.assertEqual(result.conflict_mask, 0)

    def test_gap_and_conflict_interleaved_across_bits(self):
        # 16-bit variable:
        #   piece 0: 2-byte memory read where byte0=0x00 present, byte1 missing
        #            -> low 8 bits known=0, high 8 bits unknown.
        #   piece 1: 16-bit register = 0xFFFF covering the whole variable.
        # Low 8 bits: two known sources disagree (0 vs 1) -> 8 conflicts.
        # High 8 bits: only the register is known -> consistent 1s.
        mem = MemoryMap().add(0x2000, b"\x00")
        snap = Snapshot(
            registers=RegisterFile(values={"rr": 0xFFFF}, widths={"rr": 16}),
            memory=mem,
        )
        from varrestore.model import AddressBase
        pieces = [
            Piece(MemExpr(AddressBase(0x2000), 0, 2)),
            Piece(RegExpr("rr")),
        ]
        result = restore_pieces(pieces, snap, bits=16)
        self.assertEqual(result.conflict_mask, 0x00FF)
        self.assertEqual(result.known_mask, 0xFF00)
        self.assertEqual(result.unknown_mask, 0)  # register covers everything
        self.assertEqual(result.value, 0xFF00)    # conflict low bytes -> placeholder 0
        self.assertEqual(result.conflicting_bits(), list(range(0, 8)))
        for conflict in result.conflicts:
            values = {opt.value for opt in conflict.options}
            self.assertEqual(values, {0, 1})
            kinds = {opt.source.kind for opt in conflict.options}
            self.assertEqual(kinds, {"memory", "register"})

    def test_missing_frame_base_turns_memory_piece_unknown_but_other_piece_lives(self):
        snap = Snapshot(registers=RegisterFile({"rax": 0x1234}), memory=MemoryMap())
        from varrestore.model import RegisterBase
        pieces = [
            Piece(MemExpr(RegisterBase("rbp"), 0x10, size=2), bit_width=16),
            Piece(RegExpr("rax"), bit_width=16),
        ]
        result = restore_pieces(pieces, snap, bits=16)
        self.assertEqual(result.known_mask, 0xFFFF)
        self.assertEqual(result.value, 0x1234)
        # The absent frame base is diagnosed exactly once (no duplicate eval).
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("rbp", result.warnings[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
