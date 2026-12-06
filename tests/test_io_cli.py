"""End-to-end file/JSON wiring and the command-line interface."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from reprodiff.cli import main  # noqa: E402
from reprodiff.catalog import load_catalog_file  # noqa: E402
from reprodiff.spec import load_layout_file  # noqa: E402
from synth import SynthPack, u32, u64  # noqa: E402


def build_cli_packs(child_business: bytes = b"\x01\x02\x03\x04"):
    """Two reordered packs with padding/time noise and a cross-object pointer."""
    root_a = b"ROOT" + b"\x00\x00\x00\x00" + u64(1_000) + u32(0x1111) + b"\x00\x00\x00\x00"
    child_a = b"CHLD" + b"\x00\x00\x00\x00" + u64(1_000) + b"\x01\x02\x03\x04"
    pack_a = SynthPack()
    root_a_off = pack_a.add_object(1, root_a, alignment=8)
    child_a_off = pack_a.add_object(2, child_a, alignment=16)
    pack_a.patch_u32(root_a_off + 20, child_a_off)

    root_b = b"ROOT" + b"\x99\x99\x99\x99" + u64(2_000) + u32(0x1111) + b"\x00\x00\x00\x00"
    child_b = b"CHLD" + b"\x88\x88\x88\x88" + u64(2_000) + child_business
    pack_b = SynthPack(align_fill=b"\xCC")
    child_b_off = pack_b.add_object(2, child_b, alignment=4)
    root_b_off = pack_b.add_object(1, root_b, alignment=32)
    pack_b.patch_u32(root_b_off + 20, child_b_off)

    return pack_a, pack_b


FIELDS_JSON = {
    "objects": {
        "1": [
            {"name": "magic", "offset": 0, "size": 4, "kind": "bytes"},
            {"name": "align", "offset": 4, "size": 4, "kind": "padding"},
            {"name": "built_at", "offset": 8, "size": 8, "kind": "time"},
            {"name": "version", "offset": 16, "size": 4, "kind": "bytes"},
            {"name": "child_ptr", "offset": 20, "size": 4, "kind": "pointer"},
        ],
        "2": [
            {"name": "ctype", "offset": 0, "size": 4, "kind": "bytes"},
            {"name": "pad", "offset": 4, "size": 4, "kind": "padding"},
            {"name": "built_at", "offset": 8, "size": 8, "kind": "time"},
            {"name": "data", "offset": 16, "size": 4, "kind": "bytes"},
        ],
    }
}


def write_inputs(dirpath: Path, pack_a: SynthPack, pack_b: SynthPack) -> dict[str, Path]:
    paths = {
        "left_pack": dirpath / "left.bin",
        "right_pack": dirpath / "right.bin",
        "left_catalog": dirpath / "catalog_left.json",
        "right_catalog": dirpath / "catalog_right.json",
        "fields": dirpath / "fields.json",
    }
    paths["left_pack"].write_bytes(pack_a.package("left").data)
    paths["right_pack"].write_bytes(pack_b.package("right").data)

    def catalog_json(pack: SynthPack) -> list[dict]:
        return [
            {
                "logical_id": e.logical_id,
                "offset": e.offset,
                "size": e.size,
                "name": e.name,
            }
            for e in pack.entries
        ]

    paths["left_catalog"].write_text(json.dumps({"entries": catalog_json(pack_a)}), encoding="utf-8")
    paths["right_catalog"].write_text(json.dumps({"entries": catalog_json(pack_b)}), encoding="utf-8")
    paths["fields"].write_text(json.dumps(FIELDS_JSON), encoding="utf-8")
    return paths


class FileAndCliTests(unittest.TestCase):
    def test_json_loaders_round_trip(self):
        pack_a, pack_b = build_cli_packs()
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            paths = write_inputs(d, pack_a, pack_b)
            cat_l = load_catalog_file(paths["left_catalog"])
            cat_r = load_catalog_file(paths["right_catalog"])
            layout = load_layout_file(paths["fields"])
            self.assertEqual(cat_l.get(1).offset, 0)
            self.assertEqual(cat_l.get(2).offset, 32)
            self.assertEqual(cat_r.get(2).offset, 0)
            self.assertEqual(layout.object_ids(), [1, 2])
            self.assertEqual(layout.get(1)[4].kind.value, "pointer")

    def test_cli_equivalent_exit_zero_and_json(self):
        pack_a, pack_b = build_cli_packs()
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_inputs(Path(tmp), pack_a, pack_b)
            argv = [
                "compare",
                "--left-pack", str(paths["left_pack"]),
                "--right-pack", str(paths["right_pack"]),
                "--left-catalog", str(paths["left_catalog"]),
                "--right-catalog", str(paths["right_catalog"]),
                "--fields", str(paths["fields"]),
                "--json",
            ]
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = main(argv)
            self.assertEqual(rc, 0)
            report = json.loads(stdout.getvalue())
            self.assertTrue(report["equivalent"])
            self.assertEqual(report["diff_count"], 0)
            self.assertEqual(report["ignored_count"], 4)

    def test_cli_semantic_diff_exit_one_with_path(self):
        pack_a, _ = build_cli_packs()
        _, pack_b_diff = build_cli_packs(child_business=b"\x01\x02\x03\x09")
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_inputs(Path(tmp), pack_a, pack_b_diff)

            stdout = io.StringIO()
            argv = [
                "compare",
                "--left-pack", str(paths["left_pack"]),
                "--right-pack", str(paths["right_pack"]),
                "--left-catalog", str(paths["left_catalog"]),
                "--right-catalog", str(paths["right_catalog"]),
                "--fields", str(paths["fields"]),
                "--json",
            ]
            with contextlib.redirect_stdout(stdout):
                rc = main(argv)
            self.assertEqual(rc, 1)
            report = json.loads(stdout.getvalue())
            self.assertFalse(report["equivalent"])
            # The child data diff is reached through root's pointer chain.
            self.assertEqual(
                report["first_path"],
                "root[1].child_ptr => obj[2]+0x0.data",
            )
            self.assertEqual(report["diffs"][0]["kind"], "business_bytes")
            self.assertEqual(report["diffs"][0]["details"]["first_byte_index"], 3)

            # Human-readable mode also exposes the path and exit code 1.
            text_out = io.StringIO()
            argv_text = [a for a in argv if a != "--json"]
            with contextlib.redirect_stdout(text_out):
                rc_text = main(argv_text)
            self.assertEqual(rc_text, 1)
            self.assertIn("第一处可从导出根到达的差异路径", text_out.getvalue())
            self.assertIn("root[1].child_ptr", text_out.getvalue())

    def test_cli_missing_file_exit_two(self):
        stderr = io.StringIO()
        argv = [
            "compare",
            "--left-pack", "/nonexistent/reprodiff/left.bin",
            "--right-pack", "/nonexistent/reprodiff/right.bin",
            "--left-catalog", "/nonexistent/cat_l.json",
            "--right-catalog", "/nonexistent/cat_r.json",
            "--fields", "/nonexistent/fields.json",
        ]
        with contextlib.redirect_stderr(stderr):
            rc = main(argv)
        self.assertEqual(rc, 2)
        self.assertIn("input error", stderr.getvalue())

    def test_cli_without_subcommand_returns_two(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            rc = main([])
        self.assertEqual(rc, 2)
        self.assertIn("usage", stderr.getvalue().lower())


if __name__ == "__main__":
    unittest.main()
