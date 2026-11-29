"""Regression tests for input validation and the JSON loader."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from proof_trimmer import TrimmingError, load_graph, loads_graph, parse_graph

from support import build_graph, make_package, make_version


def _minimal(**overrides):
    raw = {
        "schema_version": 1,
        "packages": [make_package("p", 1, covers=["c"])],
        "versions": [make_version("v", ["c"])],
    }
    raw.update(overrides)
    return raw


class ModelValidationTests(unittest.TestCase):
    def test_minimal_graph_parses(self):
        graph = parse_graph(_minimal())
        self.assertEqual(graph.package_ids(), ("p",))
        self.assertEqual(graph.version_ids(), ("v",))

    def test_schema_version_must_match(self):
        with self.assertRaisesRegex(TrimmingError, "schema_version"):
            parse_graph(_minimal(schema_version=2))

    def test_unknown_top_level_field_rejected(self):
        with self.assertRaisesRegex(TrimmingError, "unknown field"):
            parse_graph(_minimal(extra=1))

    def test_missing_top_level_field_rejected(self):
        raw = _minimal()
        del raw["versions"]
        with self.assertRaisesRegex(TrimmingError, "missing field"):
            parse_graph(raw)

    def test_duplicate_package_id_rejected(self):
        pkg = make_package("p", 1, covers=["c"])
        with self.assertRaisesRegex(TrimmingError, "duplicate package id"):
            parse_graph(_minimal(packages=[pkg, dict(pkg)]))

    def test_unknown_prerequisite_rejected(self):
        pkg = make_package("p", 1, covers=["c"], prereqs=["ghost"])
        with self.assertRaisesRegex(TrimmingError, "unknown prerequisite"):
            parse_graph(_minimal(packages=[pkg]))

    def test_self_prerequisite_allowed(self):
        # Cycles, including a self-loop, are explicitly in scope.
        pkg = make_package("p", 1, covers=["c"], prereqs=["p"])
        graph = parse_graph(_minimal(packages=[pkg]))
        self.assertEqual(graph.packages["p"].prereqs, ("p",))

    def test_negative_size_rejected(self):
        with self.assertRaisesRegex(TrimmingError, "size"):
            parse_graph(_minimal(packages=[make_package("p", -1, covers=["c"])]))

    def test_bool_size_rejected(self):
        with self.assertRaisesRegex(TrimmingError, "size"):
            parse_graph(_minimal(packages=[make_package("p", True, covers=["c"])]))

    def test_bad_disclosure_level_rejected(self):
        with self.assertRaisesRegex(TrimmingError, "disclosure"):
            parse_graph(
                _minimal(packages=[make_package("p", 1, covers=["c"], disclosure="secret")])
            )

    def test_duplicate_entry_in_list_rejected(self):
        pkg = make_package("p", 1, covers=["c", "c"])
        with self.assertRaisesRegex(TrimmingError, "duplicate entry"):
            parse_graph(_minimal(packages=[pkg]))

    def test_min_witness_must_reference_required_check(self):
        version = make_version("v", ["c"], {"d": 2})
        with self.assertRaisesRegex(TrimmingError, "not a required check"):
            parse_graph(
                _minimal(
                    packages=[make_package("p", 1, covers=["c"])],
                    versions=[version],
                )
            )

    def test_min_witness_must_be_positive_integer(self):
        version = make_version("v", ["c"], {"c": 0})
        with self.assertRaisesRegex(TrimmingError, ">= 1"):
            parse_graph(_minimal(versions=[version]))

    def test_empty_required_checks_rejected(self):
        with self.assertRaisesRegex(TrimmingError, "empty"):
            parse_graph(_minimal(versions=[make_version("v", [])]))

    def test_institution_in_two_groups_rejected(self):
        packages = [
            make_package("p", 1, covers=["c"], institution="i1"),
            make_package("q", 1, covers=["c"], institution="i2"),
        ]
        with self.assertRaisesRegex(TrimmingError, "both group"):
            parse_graph(
                _minimal(
                    packages=packages,
                    groups={"g1": ["i1", "i2"], "g2": ["i2"]},
                )
            )

    def test_group_may_name_unused_institution(self):
        # A group is a property of the institution space, not of this subset.
        packages = [make_package("p", 1, covers=["c"], institution="i1")]
        graph = parse_graph(
            _minimal(packages=packages, groups={"g1": ["i1", "i9"]})
        )
        self.assertEqual(graph.group_of("i1"), "group:g1")
        self.assertEqual(graph.group_of("i2"), "solo:i2")

    def test_unknown_note_type_rejected(self):
        pkg = make_package("p", 1, covers=["c"])
        pkg["note"] = 5
        with self.assertRaisesRegex(TrimmingError, "note"):
            parse_graph(_minimal(packages=[pkg]))


class LoaderTests(unittest.TestCase):
    def test_loads_graph_roundtrip(self):
        graph = loads_graph(json.dumps(_minimal()))
        self.assertEqual(graph.packages["p"].size, 1)

    def test_duplicate_json_key_rejected(self):
        text = (
            '{"schema_version": 1, "packages": [], '
            '"packages": [], "versions": []}'
        )
        with self.assertRaisesRegex(TrimmingError, "duplicate JSON key"):
            loads_graph(text)

    def test_invalid_json_rejected(self):
        with self.assertRaisesRegex(TrimmingError, "invalid JSON"):
            loads_graph("{not json")

    def test_non_object_json_rejected(self):
        with self.assertRaisesRegex(TrimmingError, "JSON object"):
            loads_graph("[]")

    def test_load_graph_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "graph.json"
            path.write_text(json.dumps(_minimal()), encoding="utf-8")
            graph = load_graph(path)
        self.assertEqual(graph.version_ids(), ("v",))

    def test_load_graph_missing_file(self):
        with self.assertRaisesRegex(TrimmingError, "cannot read"):
            load_graph("/nonexistent/graph.json")

    def test_load_graph_non_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "graph.json"
            path.write_bytes(b"\xff\xfe\x00bad")
            with self.assertRaisesRegex(TrimmingError, "UTF-8"):
                load_graph(path)


class SupportSanityTests(unittest.TestCase):
    def test_build_graph_helper_matches_parse_graph(self):
        graph = build_graph(
            [make_package("p", 2, covers=["c"])], [make_version("v", ["c"])]
        )
        self.assertEqual(graph.packages["p"].size, 2)


if __name__ == "__main__":
    unittest.main()
