"""Tests for half-open PC intervals and inline-call-instance selection."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from varrestore.errors import AmbiguousLocationError, LocationNotFoundError  # noqa: E402
from varrestore.model import (  # noqa: E402
    ConstExpr,
    LocationEntry,
    LocationRange,
    Piece,
    VariableSpec,
    normalize_inline_path,
)
from varrestore.table import LocationTable  # noqa: E402


def const_var(name: str, bits: int, start: int, end: int, value: int,
              inline_path=(), label: str | None = None) -> VariableSpec:
    entry = LocationEntry(
        range=LocationRange(start, end),
        pieces=(Piece(source=ConstExpr(value=value, width=bits)),),
        inline_path=tuple(inline_path),
        label=label,
    )
    return VariableSpec(name=name, bits=bits, entries=(entry,), scope=tuple(inline_path))


class TestHalfOpenIntervals(unittest.TestCase):
    def setUp(self):
        # Adjacent intervals: [0x100,0x200) -> constant 1; [0x200,0x300) -> 2.
        self.table = LocationTable([
            const_var("v", 8, 0x100, 0x200, 1, label="first"),
            const_var("v", 8, 0x200, 0x300, 2, label="second"),
        ])

    def test_start_inclusive(self):
        spec, entry = self.table.select("v", 0x100)
        self.assertEqual(entry.label, "first")

    def test_interior(self):
        _, entry = self.table.select("v", 0x1FF)
        self.assertEqual(entry.label, "first")

    def test_address_exactly_at_next_interval_start(self):
        # The headline boundary rule: pc == end of first == start of second
        # selects the SECOND entry (half-open [start, end)).
        _, entry = self.table.select("v", 0x200)
        self.assertEqual(entry.label, "second")

    def test_last_byte_before_boundary_still_first(self):
        _, entry = self.table.select("v", 0x1FF)
        self.assertEqual(entry.label, "first")
        _, entry = self.table.select("v", 0x2FF)
        self.assertEqual(entry.label, "second")

    def test_end_of_last_interval_has_no_entry(self):
        with self.assertRaises(LocationNotFoundError) as ctx:
            self.table.select("v", 0x300)
        self.assertEqual(ctx.exception.name, "v")
        self.assertEqual(ctx.exception.pc, 0x300)

    def test_address_below_first_interval(self):
        with self.assertRaises(LocationNotFoundError):
            self.table.select("v", 0x0FF)

    def test_hex_string_pc_accepted(self):
        _, entry = self.table.select("v", "0x200")
        self.assertEqual(entry.label, "second")


class TestInlineInstanceSelection(unittest.TestCase):
    def setUp(self):
        # Same variable name "x" in the outer layer and in one inlined layer.
        self.table = LocationTable([
            const_var("x", 32, 0x401000, 0x401100, 0xDEADBEEF,
                      inline_path=(), label="outer-x"),
            const_var("x", 16, 0x401080, 0x4010C0, 0xBABE,
                      inline_path=("inner@0x401080",), label="inner-x"),
            const_var("x", 8, 0x4010A0, 0x4010B0, 0x7E,
                      inline_path=("inner@0x401080", "inner2@0x4010A0"),
                      label="nested-x"),
            const_var("other", 8, 0x401000, 0x401100, 1, inline_path=()),
        ])

    def test_root_path_picks_outer_same_name(self):
        _, entry = self.table.select("x", 0x401020, inline_path=())
        self.assertEqual(entry.label, "outer-x")

    def test_single_inline_layer_picks_inner_same_name(self):
        _, entry = self.table.select("x", 0x401090,
                                     inline_path=("inner@0x401080",))
        self.assertEqual(entry.label, "inner-x")

    def test_nested_inline_path_picks_deepest_layer(self):
        _, entry = self.table.select(
            "x", 0x4010A5,
            inline_path=("inner@0x401080", "inner2@0x4010A0"),
        )
        self.assertEqual(entry.label, "nested-x")

    def test_pc_at_inline_region_start_with_root_path_still_outer(self):
        # 0x401080 is the start of the inline interval, but path decides too.
        _, entry = self.table.select("x", 0x401080, inline_path=())
        self.assertEqual(entry.label, "outer-x")
        _, entry = self.table.select("x", 0x401080,
                                    inline_path=("inner@0x401080",))
        self.assertEqual(entry.label, "inner-x")

    def test_wrong_inline_path_does_not_match(self):
        # PC is inside the inner interval, but the active instance key differs.
        with self.assertRaises(LocationNotFoundError):
            self.table.select("x", 0x401090, inline_path=("some-other-inline",))

    def test_inner_pc_with_root_path_selects_outer_entry(self):
        # Root entries span the whole function including the inlined region;
        # exact path matching keeps the two layers distinct.
        _, entry = self.table.select("x", 0x401090, inline_path=())
        self.assertEqual(entry.label, "outer-x")

    def test_unknown_variable_name(self):
        with self.assertRaises(LocationNotFoundError) as ctx:
            self.table.select("nope", 0x401020)
        self.assertIn("other", ctx.exception.available)

    def test_path_normalization(self):
        self.assertEqual(normalize_inline_path(None), ())
        self.assertEqual(normalize_inline_path("inner@1"), ("inner@1",))
        self.assertEqual(normalize_inline_path(["a", 2]), ("a", 2))
        self.assertEqual(normalize_inline_path(("a", "b")), ("a", "b"))
        # Selector accepts a plain string as a one-element path too.
        _, entry = self.table.select("x", 0x401090, inline_path="inner@0x401080")
        self.assertEqual(entry.label, "inner-x")


class TestAmbiguousSelection(unittest.TestCase):
    def test_overlapping_entries_same_key_raise(self):
        table = LocationTable([
            const_var("v", 8, 0x100, 0x200, 1, label="a"),
            const_var("v", 8, 0x150, 0x250, 2, label="b"),
        ])
        with self.assertRaises(AmbiguousLocationError):
            table.select("v", 0x180)

    def test_disjoint_adjacent_entries_not_ambiguous(self):
        table = LocationTable([
            const_var("v", 8, 0x100, 0x200, 1),
            const_var("v", 8, 0x200, 0x300, 2),
        ])
        self.assertEqual(len(table.matches("v", 0x200)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
