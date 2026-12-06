"""Validation, path rendering and report serialisation unit tests."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from reprodiff.model import (  # noqa: E402
    CatalogEntry,
    DiffPath,
    FieldKind,
    FieldSpec,
    FieldStep,
    RootStep,
    SemanticDiff,
    TargetStep,
)
from reprodiff.catalog import Catalog  # noqa: E402
from reprodiff.spec import Layout  # noqa: E402


class FieldSpecValidationTests(unittest.TestCase):
    def test_kind_aliases_and_coercion(self):
        self.assertIs(FieldKind.coerce("pad"), FieldKind.PADDING)
        self.assertIs(FieldKind.coerce("BUILD-TIME"), FieldKind.BUILD_TIME)
        self.assertIs(FieldKind.coerce("ptr"), FieldKind.POINTER)
        self.assertIs(FieldKind.coerce(FieldKind.BYTES), FieldKind.BYTES)
        with self.assertRaises(ValueError):
            FieldKind.coerce("mystery")

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            FieldSpec("", 0, 4)
        with self.assertRaises(ValueError):
            FieldSpec("f", -1, 4)
        with self.assertRaises(ValueError):
            FieldSpec("f", 0, 0)
        with self.assertRaises(ValueError):
            FieldSpec("f", 0, 3, FieldKind.POINTER)  # pointer width must be 1/2/4/8
        with self.assertRaises(ValueError):
            FieldSpec("f", 0, 4, endian="middle")
        with self.assertRaises(ValueError):
            FieldSpec("f", 0, 4, base="remote")

    def test_catalog_entry_validation(self):
        with self.assertRaises(TypeError):
            CatalogEntry("1", 0, 4)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            CatalogEntry(1, 0, -2)


class PathRenderingTests(unittest.TestCase):
    def test_plain_path(self):
        path = DiffPath((RootStep(7), FieldStep("payload")))
        self.assertEqual(str(path), "root[7].payload")
        self.assertEqual(path.to_list()[0]["object_id"], 7)

    def test_root_name_rendering(self):
        path = DiffPath((RootStep(1, "root"), FieldStep("magic")))
        self.assertEqual(str(path), "root[1](root).magic")

    def test_pointer_chain_path(self):
        path = DiffPath(
            (
                RootStep(1),
                FieldStep("ptr"),
                TargetStep(2, 12),
                FieldStep("data"),
            )
        )
        self.assertEqual(str(path), "root[1].ptr => obj[2]+0xc.data")

    def test_non_identifier_field_name_is_quoted(self):
        path = DiffPath((RootStep(1), FieldStep("weird-name")))
        self.assertEqual(str(path), 'root[1]["weird-name"]')

    def test_empty_path_renders_root(self):
        self.assertEqual(str(DiffPath()), "root")


class SerialisationTests(unittest.TestCase):
    def test_semantic_diff_to_dict_hex_encodes_bytes(self):
        diff = SemanticDiff(
            kind="business_bytes",
            path=DiffPath((RootStep(1), FieldStep("f"))),
            message="x",
            left=b"\xde\xad",
            right=b"\xbe\xef",
            details={"keys": {(1, 2)}, "n": 3},
        )
        data = diff.to_dict()
        self.assertEqual(data["left"], "dead")
        self.assertEqual(data["right"], "beef")
        self.assertEqual(data["path"], "root[1].f")
        self.assertEqual(data["details"]["keys"], [[1, 2]])
        self.assertEqual(data["details"]["n"], 3)

    def test_layout_from_flat_json_with_object_keys(self):
        layout = Layout.from_json(
            {
                "fields": [
                    {"object": 3, "name": "a", "offset": 0, "size": 2, "kind": "bytes"},
                    {"object_id": 3, "name": "t", "offset": 2, "size": 8, "kind": "time"},
                    {"object": 4, "name": "p", "offset": 10, "size": 4, "kind": "offset"},
                ]
            }
        )
        self.assertEqual(layout.object_ids(), [3, 4])
        specs3 = layout.get(3)
        self.assertEqual([s.name for s in specs3], ["a", "t"])
        self.assertIs(specs3[1].kind, FieldKind.BUILD_TIME)
        self.assertIs(layout.get(4)[0].kind, FieldKind.POINTER)

    def test_layout_from_nested_and_top_level_map(self):
        layout = Layout.from_json({"1": [{"name": "x", "offset": 0, "size": 1}]})
        self.assertEqual(layout.get(1)[0].name, "x")
        layout2 = Layout.from_json(
            {"objects": {"2": [{"name": "y", "offset": 0, "size": 1, "kind": "padding"}]}}
        )
        self.assertIs(layout2.get(2)[0].kind, FieldKind.PADDING)

    def test_catalog_from_shorthand_json(self):
        catalog = Catalog.from_json(
            {
                "1": {"offset": 64, "size": 128, "name": "root"},
                "2": [200, 32],
                "3": [240, 16, "alias"],
            }
        )
        self.assertEqual(catalog.sorted_ids(), [1, 2, 3])
        self.assertEqual(catalog.get(1).offset, 64)
        self.assertEqual(catalog.get(2).size, 32)
        self.assertEqual(catalog.get(3).name, "alias")
        hits = catalog.resolve(210)
        self.assertEqual([h.logical_id for h in hits], [2])
        self.assertEqual(hits[0].inner_offset, 10)


if __name__ == "__main__":
    unittest.main()
