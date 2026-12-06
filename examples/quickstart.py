#!/usr/bin/env python3
"""Offline quickstart for reprodiff (stdlib only).

Builds two pairs of synthetic resource packages in memory:

1. two architectures with reordered objects, alignment gaps, different
   padding bytes / build timestamps and different physical pointer offsets
   -> semantically equivalent;
2. one package where two catalog entries share one object and another where
   the shared object was split into two copies, one carrying a changed
   business byte -> the difference path is located.

Run from the repository root or directly::

    python examples/quickstart.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from reprodiff import (  # noqa: E402
    Catalog,
    CatalogEntry,
    FieldKind,
    FieldSpec,
    Layout,
    Package,
    compare_packages,
)


def u32(value: int, endian: str = "little") -> bytes:
    return int(value).to_bytes(4, byteorder=endian)


def u64(value: int) -> bytes:
    return int(value).to_bytes(8, byteorder="little")


ROOT_LAYOUT = Layout(
    {
        1: [
            FieldSpec("magic", 0, 4, FieldKind.BYTES),
            FieldSpec("align", 4, 4, FieldKind.PADDING),
            FieldSpec("built_at", 8, 8, FieldKind.BUILD_TIME),
            FieldSpec("version", 16, 4, FieldKind.BYTES),
            FieldSpec("child_ptr", 20, 4, FieldKind.POINTER),
        ],
        2: [
            FieldSpec("ctype", 0, 4, FieldKind.BYTES),
            FieldSpec("pad", 4, 4, FieldKind.PADDING),
            FieldSpec("built_at", 8, 8, FieldKind.BUILD_TIME),
            FieldSpec("payload", 16, 4, FieldKind.BYTES),
        ],
    }
)


def shared_fields() -> list[FieldSpec]:
    return [
        FieldSpec("magic", 0, 4, FieldKind.BYTES),
        FieldSpec("pad", 4, 4, FieldKind.PADDING),
        FieldSpec("payload", 8, 16, FieldKind.BYTES),
        FieldSpec("tag", 24, 4, FieldKind.BYTES),
        FieldSpec("tail_pad", 28, 4, FieldKind.PADDING),
    ]


def build_equivalent_pair() -> tuple[Package, Package]:
    # Architecture A: root @0 (24 bytes), 8 alignment bytes, child @32.
    pack_a = bytearray()
    root_a = b"RPKG" + b"\x00\x00\x00\x00" + u64(1_700_000_000) + u32(0x00010002) + b"\x00\x00\x00\x00"
    pack_a += root_a
    pack_a += b"\xAA" * 8
    child_off_a = len(pack_a)
    pack_a += b"CHLD" + b"\x00\x00\x00\x00" + u64(1_700_000_000) + b"\xde\xad\xbe\xef"
    pack_a[20:24] = u32(child_off_a)
    catalog_a = Catalog(
        [CatalogEntry(1, 0, 24, "root"), CatalogEntry(2, child_off_a, 20, "child")]
    )

    # Architecture B: child @0, 12 alignment bytes, root @32 (different order).
    pack_b = bytearray()
    pack_b += b"CHLD" + b"\x77\x77\x77\x77" + u64(1_700_000_999) + b"\xde\xad\xbe\xef"
    pack_b += b"\xBB" * 12
    root_off_b = len(pack_b)
    root_b = b"RPKG" + b"\x55\x55\x55\x55" + u64(1_700_000_999) + u32(0x00010002) + b"\x00\x00\x00\x00"
    pack_b += root_b
    pack_b[root_off_b + 20 : root_off_b + 24] = u32(0)  # child lives at offset 0
    catalog_b = Catalog(
        [CatalogEntry(2, 0, 20, "child"), CatalogEntry(1, root_off_b, 24, "root")]
    )

    return Package(bytes(pack_a), catalog_a, "build-machine-A"), Package(
        bytes(pack_b), catalog_b, "build-machine-B"
    )


def build_split_pair() -> tuple[Package, Package, Layout]:
    shared = b"SHRD" + b"\x00\x00\x00\x00" + b"0123456789abcdef" + u32(0x12345678) + b"\x00\x00\x00\x00"
    divergent = (
        b"SHRD"
        + b"\xAA\xAA\xAA\xAA"
        + b"012X456789abcdef"  # one business byte changed (index 3)
        + u32(0x12345678)
        + b"\xBB\xBB\xBB\xBB"
    )
    root_payload = b"ROOT" + b"\x00\x00\x00\x00" + b"rootdata"  # 16 bytes

    # Left: root @0; logical objects 2 and 3 share the same range @16.
    pack_a = bytearray()
    pack_a += root_payload
    shared_off = len(pack_a)  # 16
    pack_a += shared
    pack_a[4:8] = u32(shared_off)  # root.ptr -> shared
    catalog_a = Catalog(
        [
            CatalogEntry(1, 0, 16),
            CatalogEntry(2, shared_off, 32),
            CatalogEntry(3, shared_off, 32),  # alias: same physical object
        ]
    )

    # Right: object 2 copy @0; root @32; object 3 independent copy @48.
    pack_b = bytearray()
    pack_b += shared  # copy of object 2
    root_off = len(pack_b)  # 32
    pack_b += root_payload
    copy3_off = len(pack_b)  # 48
    pack_b += divergent  # independent copy of object 3 with a changed byte
    pack_b[root_off + 4 : root_off + 8] = u32(0)  # root.ptr -> copy of object 2
    catalog_b = Catalog(
        [
            CatalogEntry(2, 0, 32),
            CatalogEntry(1, root_off, 16),
            CatalogEntry(3, copy3_off, 32),
        ]
    )

    layout = Layout(
        {
            1: [
                FieldSpec("magic", 0, 4, FieldKind.BYTES),
                FieldSpec("ptr", 4, 4, FieldKind.POINTER),
                FieldSpec("note", 8, 8, FieldKind.BYTES),
            ],
            2: shared_fields(),
            3: shared_fields(),
        }
    )
    return (
        Package(bytes(pack_a), catalog_a, "A-shared"),
        Package(bytes(pack_b), catalog_b, "B-split"),
        layout,
    )


def main() -> int:
    left, right = build_equivalent_pair()
    report = compare_packages(left, right, ROOT_LAYOUT)
    print("=" * 72)
    print("Demo 1: reordering + alignment + padding/time noise")
    print("=" * 72)
    print(report.format_text())

    left2, right2, layout2 = build_split_pair()
    report2 = compare_packages(left2, right2, layout2)
    print("=" * 72)
    print("Demo 2: shared object split into independent copies")
    print("=" * 72)
    print(report2.format_text(limit=10))
    if report2.first is not None:
        print(f"First reachable semantic difference path: {report2.first.path_text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
