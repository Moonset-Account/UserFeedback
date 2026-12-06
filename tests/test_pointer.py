"""Pointer normalisation: logical target id + in-object displacement."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from reprodiff import DiffKind, FieldKind, FieldSpec, Layout, compare_packages  # noqa: E402
from synth import SynthPack, u32, u64  # noqa: E402

CHILD_PAYLOAD_A = b"CHLD" + b"\x00\x00\x00\x00" + u64(1_700_000_000) + b"\xde\xad\xbe\xef"
CHILD_PAYLOAD_B = b"CHLD" + b"\x77\x77\x77\x77" + u64(1_700_000_999) + b"\xde\xad\xbe\xef"

PTR_LAYOUT = Layout(
    {
        1: [
            FieldSpec("marker", 0, 4, FieldKind.BYTES),
            FieldSpec("p", 4, 4, FieldKind.POINTER, endian="little", base="package"),
        ],
        2: [
            FieldSpec("ctype", 0, 4, FieldKind.BYTES),
            FieldSpec("pad", 4, 4, FieldKind.PADDING),
            FieldSpec("built_at", 8, 8, FieldKind.BUILD_TIME),
            FieldSpec("data", 16, 4, FieldKind.BYTES),
        ],
    }
)

PTR_LAYOUT_BIG = Layout(
    {
        1: [
            FieldSpec("marker", 0, 4, FieldKind.BYTES),
            FieldSpec("p", 4, 4, FieldKind.POINTER, endian="big", base="package"),
        ],
        2: PTR_LAYOUT.get(2),
    }
)


def build_interior_pair(right_target_address: int | None = None):
    """A: root@0 -> child@16+8 ; B: child@0, root@32.

    If ``right_target_address`` is None the B pointer targets child+8 (equal
    semantic target).  Otherwise it is the absolute B address to encode.
    """
    pack_a = SynthPack()
    root_a_off = pack_a.add_object(1, b"ROOT" + b"\x00\x00\x00\x00", alignment=1)
    child_a_off = pack_a.add_object(2, CHILD_PAYLOAD_A, alignment=16)
    assert root_a_off == 0 and child_a_off == 16
    pack_a.patch_u32(root_a_off + 4, child_a_off + 8)

    pack_b = SynthPack(align_fill=b"\xBB")
    child_b_off = pack_b.add_object(2, CHILD_PAYLOAD_B, alignment=4)
    root_b_off = pack_b.add_object(1, b"ROOT" + b"\x00\x00\x00\x00", alignment=32)
    assert child_b_off == 0 and root_b_off == 32
    target_b = child_b_off + 8 if right_target_address is None else right_target_address
    pack_b.patch_u32(root_b_off + 4, target_b)

    return pack_a.package("A"), pack_b.package("B")


class PointerSemanticsTests(unittest.TestCase):
    def test_pointer_compared_by_logical_id_and_inner_offset(self):
        left, right = build_interior_pair()
        # Raw pointer values differ (A=24, B=8) because placement differs.
        self.assertNotEqual(left.data[4:8], right.data[36:40])
        report = compare_packages(left, right, PTR_LAYOUT)
        self.assertTrue(report.equivalent, msg=report.format_text())
        self.assertEqual(report.diffs, [])

    def test_different_inner_offset_is_semantic_diff(self):
        left, right = build_interior_pair(right_target_address=12)  # child+12
        report = compare_packages(left, right, PTR_LAYOUT)
        self.assertFalse(report.equivalent)
        self.assertEqual(len(report.diffs), 1)
        diff = report.first
        self.assertEqual(diff.kind, DiffKind.POINTER_TARGET)
        self.assertEqual(diff.path_text, "root[1].p")
        self.assertEqual(diff.details["left_targets"], [[2, 8]])
        self.assertEqual(diff.details["right_targets"], [[2, 12]])
        self.assertIn("#2+0xc", diff.message)

    def test_different_target_logical_id_is_semantic_diff(self):
        # B pointer points at its own root object (id 1) instead of child 2.
        left, right = build_interior_pair(right_target_address=32)
        report = compare_packages(left, right, PTR_LAYOUT)
        self.assertEqual(report.first.kind, DiffKind.POINTER_TARGET)
        self.assertEqual(report.first.path_text, "root[1].p")
        self.assertEqual(report.first.details["left_targets"], [[2, 8]])
        self.assertEqual(report.first.details["right_targets"], [[1, 0]])
        self.assertEqual(report.first.details["common_targets"], [])

    def test_big_endian_pointer_decoded(self):
        pack_a = SynthPack()
        root_a = pack_a.add_object(1, b"ROOT" + b"\x00\x00\x00\x00")
        child_a = pack_a.add_object(2, CHILD_PAYLOAD_A, alignment=16)
        pack_a.patch(root_a + 4, u32(child_a + 8, endian="big"))

        pack_b = SynthPack()
        child_b = pack_b.add_object(2, CHILD_PAYLOAD_B)
        root_b = pack_b.add_object(1, b"ROOT" + b"\x00\x00\x00\x00", alignment=16)
        pack_b.patch(root_b + 4, u32(child_b + 8, endian="big"))

        report = compare_packages(pack_a.package(), pack_b.package(), PTR_LAYOUT_BIG)
        self.assertTrue(report.equivalent, msg=report.format_text())

    def test_object_relative_base(self):
        """base='object': value is relative to the containing object start."""
        layout = Layout(
            {
                1: [
                    FieldSpec("marker", 0, 4, FieldKind.BYTES),
                    FieldSpec("p", 4, 4, FieldKind.POINTER, base="object"),
                ],
                2: PTR_LAYOUT.get(2),
                9: [FieldSpec("filler", 0, 16, FieldKind.BYTES)],
            }
        )
        filler = b"FILLER-DUMMY-000"

        pack_a = SynthPack()
        pack_a.add_object(9, filler)  # off 0..16
        root_a = pack_a.add_object(1, b"ROOT" + b"\x00\x00\x00\x00", alignment=8)
        child_a = pack_a.add_object(2, CHILD_PAYLOAD_A, alignment=16)
        self.assertEqual((root_a, child_a), (16, 32))
        pack_a.patch_u32(root_a + 4, (child_a + 8) - root_a)  # 24

        pack_b = SynthPack(align_fill=b"\xBB")
        pack_b.add_object(9, filler)  # off 0..16
        root_b = pack_b.add_object(1, b"ROOT" + b"\x00\x00\x00\x00", alignment=32)
        child_b = pack_b.add_object(2, CHILD_PAYLOAD_B, alignment=16)
        self.assertEqual((root_b, child_b), (32, 48))
        pack_b.patch_u32(root_b + 4, (child_b + 8) - root_b)  # 24

        report = compare_packages(pack_a.package("A"), pack_b.package("B"), layout)
        self.assertTrue(report.equivalent, msg=report.format_text())

    def test_field_relative_base(self):
        """base='field': value is relative to the pointer field itself."""
        layout = Layout(
            {
                1: [
                    FieldSpec("marker", 0, 4, FieldKind.BYTES),
                    FieldSpec("p", 4, 4, FieldKind.POINTER, base="field"),
                ],
                2: PTR_LAYOUT.get(2),
                9: [FieldSpec("filler", 0, 16, FieldKind.BYTES)],
            }
        )
        filler = b"FILLER-DUMMY-000"

        pack_a = SynthPack()
        pack_a.add_object(9, filler)
        root_a = pack_a.add_object(1, b"ROOT" + b"\x00\x00\x00\x00", alignment=8)
        child_a = pack_a.add_object(2, CHILD_PAYLOAD_A, alignment=16)
        field_abs_a = root_a + 4
        pack_a.patch_u32(field_abs_a, (child_a + 8) - field_abs_a)  # 40-20=20

        pack_b = SynthPack(align_fill=b"\xBB")
        pack_b.add_object(9, filler)
        root_b = pack_b.add_object(1, b"ROOT" + b"\x00\x00\x00\x00", alignment=32)
        child_b = pack_b.add_object(2, CHILD_PAYLOAD_B, alignment=16)
        field_abs_b = root_b + 4
        pack_b.patch_u32(field_abs_b, (child_b + 8) - field_abs_b)  # 56-36=20

        report = compare_packages(pack_a.package("A"), pack_b.package("B"), layout)
        self.assertTrue(report.equivalent, msg=report.format_text())

    def test_dangling_pointer_reported(self):
        layout = Layout(
            {1: [
                FieldSpec("marker", 0, 4, FieldKind.BYTES),
                FieldSpec("p", 4, 4, FieldKind.POINTER),
            ]}
        )
        pack = SynthPack()
        pack.add_object(1, b"ROOT" + u32(0x00009999))
        report = compare_packages(pack.package("A"), pack.package("B"), layout)
        self.assertFalse(report.equivalent)
        self.assertEqual(report.first.kind, DiffKind.POINTER_UNRESOLVED)
        self.assertEqual(report.first.path_text, "root[1].p")
        self.assertIn("未解析", report.first.message)


if __name__ == "__main__":
    unittest.main()
