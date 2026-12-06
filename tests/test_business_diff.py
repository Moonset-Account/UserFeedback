"""Business field byte comparison and first-path reporting."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from reprodiff import (  # noqa: E402
    CompareOptions,
    DiffKind,
    Layout,
    compare_packages,
    Catalog,
    CatalogEntry,
    Package,
    FieldSpec,
    FieldKind,
)
from synth import SynthPack  # noqa: E402


class BusinessByteDiffTests(unittest.TestCase):
    def test_first_diff_path_locates_field_and_byte(self):
        layout = Layout(
            {
                7: [
                    FieldSpec("magic", 0, 4, FieldKind.BYTES),
                    FieldSpec("pad", 4, 4, FieldKind.PADDING),
                    FieldSpec("payload", 8, 8, FieldKind.BYTES),
                ]
            }
        )

        pack_a = SynthPack()
        dummy_a = pack_a.add_object(9, b"DUMMY", alignment=1)
        self.assertEqual(dummy_a, 0)
        root_off_a = pack_a.add_object(
            7, b"LOGO" + b"\x00\x00\x00\x00" + b"abcdefgh", alignment=16
        )
        self.assertEqual(root_off_a, 16)  # 5 bytes -> pad to 16

        pack_b = SynthPack(align_fill=b"\xCC")
        root_off_b = pack_b.add_object(
            7, b"LOGO" + b"\x11\x22\x33\x44" + b"abXdefgh", alignment=1
        )
        self.assertEqual(root_off_b, 0)
        dummy_b = pack_b.add_object(9, b"DUMMY", alignment=8)
        self.assertEqual(dummy_b, 16)  # object 7 is 16 bytes -> aligned

        report = compare_packages(pack_a.package("A"), pack_b.package("B"), layout)

        self.assertFalse(report.equivalent)
        self.assertEqual(len(report.diffs), 1, msg=report.format_text())
        first = report.first
        self.assertIsNotNone(first)
        self.assertEqual(first.kind, DiffKind.BUSINESS_BYTES)
        self.assertEqual(first.path_text, "root[7].payload")
        self.assertEqual(first.details["first_byte_index"], 2)
        self.assertEqual(first.details["object_byte_offset"], 10)  # field off 8 + 2
        self.assertEqual(first.left, b"abcdefgh")
        self.assertEqual(first.right, b"abXdefgh")
        # The unknown dummy object 9 is compared whole and is equal.
        self.assertIsNone(report.find("root[9]"))

    def test_diffs_follow_field_order_and_first_is_recorded(self):
        layout = Layout(
            {
                1: [
                    FieldSpec("a", 0, 4, FieldKind.BYTES),
                    FieldSpec("b", 4, 4, FieldKind.BYTES),
                ]
            }
        )
        pack_a = SynthPack()
        pack_a.add_object(1, b"aaaa" + b"bbbb")
        pack_b = SynthPack()
        pack_b.add_object(1, b"aXaa" + b"bbYb")

        report = compare_packages(pack_a.package(), pack_b.package(), layout)
        self.assertEqual(
            [d.path_text for d in report.diffs],
            ["root[1].a", "root[1].b"],
        )
        self.assertEqual(report.first.path_text, "root[1].a")
        self.assertEqual(report.first.details["first_byte_index"], 1)
        self.assertEqual(report.by_kind(DiffKind.BUSINESS_BYTES).__len__(), 2)

    def test_whole_object_fallback_without_layout(self):
        left = Package(b"shared-bytes-A", Catalog([CatalogEntry(1, 0, 14)]), "L")
        right = Package(b"shared-bytes-B", Catalog([CatalogEntry(1, 0, 14)]), "R")
        report = compare_packages(left, right, Layout({}))
        self.assertFalse(report.equivalent)
        self.assertEqual(report.first.kind, DiffKind.BUSINESS_BYTES)
        self.assertIn("@whole_object", report.first.path_text)

    def test_field_out_of_bounds_is_reported(self):
        data = b"\x00" * 16
        left = Package(data, Catalog([CatalogEntry(1, 0, 8)]), "L")
        right = Package(data, Catalog([CatalogEntry(1, 0, 8)]), "R")
        layout = Layout({1: [FieldSpec("too_wide", 4, 8, FieldKind.BYTES)]})
        report = compare_packages(
            left, right, layout, CompareOptions(check_sharing_topology=False)
        )
        self.assertEqual(report.first.kind, DiffKind.FIELD_OUT_OF_BOUNDS)
        self.assertEqual(report.first.path_text, "root[1].too_wide")

    def test_equal_business_bytes_with_different_padding_is_equivalent(self):
        layout = Layout(
            {
                1: [
                    FieldSpec("magic", 0, 4, FieldKind.BYTES),
                    FieldSpec("pad", 4, 4, FieldKind.PADDING),
                    FieldSpec("data", 8, 4, FieldKind.BYTES),
                ]
            }
        )
        pack_a = SynthPack()
        pack_a.add_object(1, b"MAGI" + b"\x00\x00\x00\x00" + b"\x01\x02\x03\x04")
        pack_b = SynthPack()
        pack_b.add_object(1, b"MAGI" + b"\xff\xff\xff\xff" + b"\x01\x02\x03\x04")
        report = compare_packages(pack_a.package(), pack_b.package(), layout)
        self.assertTrue(report.equivalent, msg=report.format_text())


if __name__ == "__main__":
    unittest.main()
