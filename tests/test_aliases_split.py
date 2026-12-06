"""Aliasing and the shared-object -> split-copies scenario.

Covers:
* several catalog entries in one package pointing at the same physical object;
* identical alias topology under object reordering -> equivalent;
* a originally shared object split into two independent copies with a byte
  difference in one copy -> the difference is located at the logical path;
* identical split copies -> the topology change is still reported.
"""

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
    Catalog,
    CatalogEntry,
    DiffKind,
    FieldKind,
    FieldSpec,
    Layout,
    compare_packages,
)
from synth import SynthPack, u32  # noqa: E402

SHARED_DATA_A = b"0123456789abcdef"
SHARED_DATA_DIFF = b"012X456789abcdef"  # byte index 3 changed


def shared_blob(data16: bytes, pad1: bytes = b"\x00\x00\x00\x00", tail: bytes = b"\x00\x00\x00\x00") -> bytes:
    assert len(data16) == 16 and len(pad1) == 4 and len(tail) == 4
    return b"SHRD" + pad1 + data16 + u32(0x12345678) + tail  # 32 bytes


SHARED_BLOB_A = shared_blob(SHARED_DATA_A)
SHARED_BLOB_DIFF = shared_blob(SHARED_DATA_DIFF, pad1=b"\xAA\xAA\xAA\xAA", tail=b"\xBB\xBB\xBB\xBB")

SHARED_LAYOUT = Layout(
    {
        2: [
            FieldSpec("magic", 0, 4, FieldKind.BYTES),
            FieldSpec("pad", 4, 4, FieldKind.PADDING),
            FieldSpec("payload", 8, 16, FieldKind.BYTES),
            FieldSpec("tag", 24, 4, FieldKind.BYTES),
            FieldSpec("tail_pad", 28, 4, FieldKind.PADDING),
        ],
        3: [
            FieldSpec("magic", 0, 4, FieldKind.BYTES),
            FieldSpec("pad", 4, 4, FieldKind.PADDING),
            FieldSpec("payload", 8, 16, FieldKind.BYTES),
            FieldSpec("tag", 24, 4, FieldKind.BYTES),
            FieldSpec("tail_pad", 28, 4, FieldKind.PADDING),
        ],
    }
)

ROOT_ALIAS_LAYOUT = Layout(
    {
        1: [
            FieldSpec("magic", 0, 4, FieldKind.BYTES),
            FieldSpec("ptr", 4, 4, FieldKind.POINTER),
            FieldSpec("note", 8, 8, FieldKind.BYTES),
        ],
        2: SHARED_LAYOUT.get(2),
        3: SHARED_LAYOUT.get(3),
    }
)

ROOT_PAYLOAD = b"ROOT" + b"\x00\x00\x00\x00" + b"rootdata"  # 16 bytes, ptr patched


def build_shared_left() -> SynthPack:
    """Architecture A: entries 2 and 3 share physical range @0x10."""
    pack = SynthPack(align_fill=b"\xAA")
    root_off = pack.add_object(1, ROOT_PAYLOAD, alignment=1)
    shared_off = pack.add_object(2, SHARED_BLOB_A, alignment=16)
    assert root_off == 0 and shared_off == 16
    pack.add_catalog_entry(3, shared_off, len(SHARED_BLOB_A))
    pack.patch_u32(root_off + 4, shared_off)
    return pack


def build_aliased_right() -> SynthPack:
    """Architecture B: same sharing topology, different physical order."""
    pack = SynthPack(align_fill=b"\xBB")
    shared_off = pack.add_object(2, SHARED_BLOB_A, alignment=16)
    root_off = pack.add_object(1, ROOT_PAYLOAD, alignment=32)
    assert shared_off == 0 and root_off == 32
    pack.add_catalog_entry(3, shared_off, len(SHARED_BLOB_A))
    pack.patch_u32(root_off + 4, shared_off)
    return pack


def build_split_right(divergent: bool) -> SynthPack:
    """Architecture B variant: 2 and 3 are independent copies."""
    pack = SynthPack(align_fill=b"\xBB")
    copy2_off = pack.add_object(2, SHARED_BLOB_A, alignment=16)
    root_off = pack.add_object(1, ROOT_PAYLOAD, alignment=32)
    copy3_blob = SHARED_BLOB_DIFF if divergent else SHARED_BLOB_A
    copy3_off = pack.add_object(3, copy3_blob, alignment=16)
    assert copy2_off == 0 and root_off == 32 and copy3_off == 48
    pack.patch_u32(root_off + 4, copy2_off)  # root pointer now names copy 2 only
    return pack


class AliasCatalogTests(unittest.TestCase):
    def test_resolve_returns_all_aliased_entries(self):
        catalog = Catalog(
            [
                CatalogEntry(2, 16, 32),
                CatalogEntry(3, 16, 32),
                CatalogEntry(1, 0, 16),
            ]
        )
        hits = catalog.resolve(20)
        self.assertEqual({hit.logical_id for hit in hits}, {2, 3})
        self.assertEqual({hit.inner_offset for hit in hits}, {4})
        self.assertEqual(catalog.share_groups(), [frozenset({2, 3})])
        self.assertEqual(catalog.share_edges(), frozenset({(2, 3)}))

    def test_duplicate_logical_ids_rejected(self):
        with self.assertRaises(ValueError):
            Catalog([CatalogEntry(1, 0, 4), CatalogEntry(1, 8, 4)])


class AliasComparisonTests(unittest.TestCase):
    def test_same_alias_topology_under_reorder_is_equivalent(self):
        left = build_shared_left().package("A-shared")
        right = build_aliased_right().package("B-shared")
        self.assertEqual(left.catalog.share_edges(), right.catalog.share_edges())

        report = compare_packages(left, right, ROOT_ALIAS_LAYOUT)
        self.assertTrue(report.equivalent, msg=report.format_text())
        self.assertEqual(report.diffs, [])

    def test_shared_split_with_divergent_copy_is_located(self):
        left = build_shared_left().package("A-shared")
        right = build_split_right(divergent=True).package("B-split")

        report = compare_packages(left, right, ROOT_ALIAS_LAYOUT)
        self.assertFalse(report.equivalent)
        paths = [d.path_text for d in report.diffs]

        # Traversal order: root pointer alias-set change, then the independent
        # copy #3 content difference at its own root path, then topology.
        self.assertEqual(
            paths,
            ["root[1].ptr", "root[3].payload", "root[2]"],
        )
        pointer_diff = report.first
        self.assertEqual(pointer_diff.kind, DiffKind.POINTER_TARGET)
        self.assertEqual(pointer_diff.details["left_targets"], [[2, 0], [3, 0]])
        self.assertEqual(pointer_diff.details["right_targets"], [[2, 0]])

        split_diff = report.find("root[3].payload")
        self.assertIsNotNone(split_diff)
        self.assertEqual(split_diff.kind, DiffKind.BUSINESS_BYTES)
        self.assertEqual(split_diff.details["first_byte_index"], 3)
        self.assertEqual(split_diff.details["object_byte_offset"], 11)  # 8 + 3

        topology = report.by_kind(DiffKind.SHARING_TOPOLOGY_CHANGED)
        self.assertEqual(len(topology), 1)
        self.assertEqual(topology[0].details["left_shared_groups"], [[2, 3]])
        self.assertEqual(topology[0].details["right_shared_groups"], [])

    def test_split_copy_difference_is_first_root_reachable_path(self):
        # No pointer fields: the export-root walk compares catalog entries in
        # logical-id order; the split copy's byte difference is the first diff.
        left_pack = SynthPack()
        shared_off = left_pack.add_object(2, SHARED_BLOB_A, alignment=16)
        left_pack.add_catalog_entry(3, shared_off, len(SHARED_BLOB_A))
        left = left_pack.package("A")

        right_pack = SynthPack()
        right_pack.add_object(2, SHARED_BLOB_A, alignment=16)
        copy3_off = right_pack.add_object(3, SHARED_BLOB_DIFF, alignment=16)
        self.assertEqual(copy3_off, 32)
        right = right_pack.package("B")

        report = compare_packages(left, right, SHARED_LAYOUT)
        self.assertFalse(report.equivalent)
        self.assertEqual(report.first.kind, DiffKind.BUSINESS_BYTES)
        self.assertEqual(report.first.path_text, "root[3].payload")
        self.assertEqual(report.first.details["first_byte_index"], 3)

    def test_identical_split_copies_still_reports_topology_change(self):
        left_pack = SynthPack()
        shared_off = left_pack.add_object(2, SHARED_BLOB_A, alignment=16)
        left_pack.add_catalog_entry(3, shared_off, len(SHARED_BLOB_A))
        left = left_pack.package("A")

        right_pack = SynthPack()
        right_pack.add_object(2, SHARED_BLOB_A, alignment=16)
        right_pack.add_object(3, SHARED_BLOB_A, alignment=16)  # identical copy
        right = right_pack.package("B")

        report = compare_packages(left, right, SHARED_LAYOUT)
        self.assertFalse(report.equivalent)
        self.assertEqual(len(report.diffs), 1)
        self.assertEqual(report.first.kind, DiffKind.SHARING_TOPOLOGY_CHANGED)
        self.assertEqual(report.by_kind(DiffKind.BUSINESS_BYTES), [])


if __name__ == "__main__":
    unittest.main()
