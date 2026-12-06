"""Circular reference handling: termination, cycle recording and paths."""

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
from synth import SynthPack, u32  # noqa: E402


CYCLE_LAYOUT = Layout(
    {
        1: [
            FieldSpec("name", 0, 4, FieldKind.BYTES),
            FieldSpec("to2", 4, 4, FieldKind.POINTER),
        ],
        2: [
            FieldSpec("name", 0, 4, FieldKind.BYTES),
            FieldSpec("to1", 4, 4, FieldKind.POINTER),
        ],
    }
)


def build_cycle_pair(*, obj2_name_b: bytes = b"OBJ2", wrong_back_pointer: bool = False):
    """Two objects pointing at each other, laid out in opposite orders."""
    # Pack A: object 1 at 0, object 2 at 64.
    pack_a = SynthPack(align_fill=b"\xAA")
    o1_a = pack_a.add_object(1, b"OBJ1" + b"\x00\x00\x00\x00", alignment=1)
    o2_a = pack_a.add_object(2, b"OBJ2" + b"\x00\x00\x00\x00", alignment=64)
    assert o1_a == 0 and o2_a == 64
    pack_a.patch_u32(o1_a + 4, o2_a)  # 1.to2 -> object 2
    pack_a.patch_u32(o2_a + 4, o1_a)  # 2.to1 -> object 1

    # Pack B: object 2 at 0, object 1 at 64 (reorder).
    pack_b = SynthPack(align_fill=b"\xBB")
    o2_b = pack_b.add_object(2, obj2_name_b + b"\x00\x00\x00\x00", alignment=1)
    o1_b = pack_b.add_object(1, b"OBJ1" + b"\x00\x00\x00\x00", alignment=64)
    assert o2_b == 0 and o1_b == 64
    pack_b.patch_u32(o1_b + 4, o2_b)  # 1.to2 -> object 2
    back_target = o2_b if wrong_back_pointer else o1_b
    pack_b.patch_u32(o2_b + 4, back_target)  # 2.to1 (or wrongly -> 2)

    return pack_a.package("A"), pack_b.package("B")


class CycleTests(unittest.TestCase):
    def test_mutual_cycle_terminates_and_is_equivalent(self):
        left, right = build_cycle_pair()
        # This call returning is itself the termination guarantee.
        report = compare_packages(left, right, CYCLE_LAYOUT)
        self.assertTrue(report.equivalent, msg=report.format_text())
        self.assertEqual(report.diffs, [])
        self.assertGreaterEqual(len(report.cycles), 1)
        cycle_chains = [tuple(c.cycle) for c in report.cycles]
        self.assertTrue(any(chain[:3] == (1, 2, 1) for chain in cycle_chains), cycle_chains)

    def test_business_diff_inside_cycle_has_pointer_chain_path(self):
        left, right = build_cycle_pair(obj2_name_b=b"OBJX")  # byte difference in object 2
        report = compare_packages(left, right, CYCLE_LAYOUT)
        self.assertFalse(report.equivalent)
        business = report.by_kind(DiffKind.BUSINESS_BYTES)
        self.assertEqual(len(business), 1)
        path = business[0].path_text
        # Reached from root[1] via 1.to2 -> obj[2], then its name field.
        self.assertEqual(path, "root[1].to2 => obj[2]+0x0.name")
        self.assertEqual(business[0].details["first_byte_index"], 3)  # '2' -> 'X'

    def test_pointer_mismatch_inside_cycle_is_reported_with_path(self):
        left, right = build_cycle_pair(wrong_back_pointer=True)
        report = compare_packages(left, right, CYCLE_LAYOUT)
        pointer_diffs = report.by_kind(DiffKind.POINTER_TARGET)
        self.assertEqual(len(pointer_diffs), 1)
        diff = pointer_diffs[0]
        self.assertEqual(diff.path_text, "root[1].to2 => obj[2]+0x0.to1")
        self.assertEqual(diff.details["left_targets"], [[1, 0]])
        self.assertEqual(diff.details["right_targets"], [[2, 0]])
        # The engine still terminated and reported the mismatch at the
        # pointer-chain path instead of looping on the inconsistent graph.
        self.assertEqual(report.by_kind(DiffKind.BUSINESS_BYTES), [])

    def test_self_referential_object(self):
        layout = Layout(
            {1: [
                FieldSpec("name", 0, 4, FieldKind.BYTES),
                FieldSpec("self_ptr", 4, 4, FieldKind.POINTER),
            ]}
        )
        pack = SynthPack()
        off = pack.add_object(1, b"SELF" + u32(0))
        pack.patch_u32(off + 4, off)  # points at its own start
        report = compare_packages(pack.package("A"), pack.package("B"), layout)
        self.assertTrue(report.equivalent, msg=report.format_text())
        self.assertTrue(any(c.cycle[:2] == (1, 1) for c in report.cycles))


if __name__ == "__main__":
    unittest.main()
