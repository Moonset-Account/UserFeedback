"""Happy path: two architectures, reordered objects and permitted noise."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from reprodiff import CompareOptions, compare_packages  # noqa: E402
from synth import SynthPack, u32, u64  # noqa: E402
from helpers import ROOT_LAYOUT  # noqa: E402


def root_payload(pad_bytes: bytes, time_value: int, version: int) -> bytearray:
    # magic(0..4) | padding(4..8) | build_time(8..16) | version(16..20) | ptr(20..24)
    payload = bytearray(b"RPKG")
    payload += pad_bytes
    payload += u64(time_value)
    payload += u32(version)
    payload += b"\x00\x00\x00\x00"  # pointer patched later
    assert len(payload) == 24
    return payload


def child_payload(pad_bytes: bytes, time_value: int, business: bytes) -> bytearray:
    # ctype(0..4) | padding(4..8) | build_time(8..16) | payload(16..20)
    payload = bytearray(b"CHLD")
    payload += pad_bytes
    payload += u64(time_value)
    payload += business
    assert len(payload) == 20
    return payload


class EquivalenceTests(unittest.TestCase):
    def build_pairs(self):
        # ---- Architecture A: root first, child after a 16-byte alignment ----
        pack_a = SynthPack(align_fill=b"\xAA")
        root_a = root_payload(b"\x00\x00\x00\x00", 1_700_000_000, 0x00010002)
        root_off_a = pack_a.add_object(1, bytes(root_a), alignment=8, name="root")
        child_a = child_payload(b"\x00\x00\x00\x00", 1_700_000_000, b"\xde\xad\xbe\xef")
        child_off_a = pack_a.add_object(2, bytes(child_a), alignment=16, name="child")
        pack_a.patch_u32(root_off_a + 20, child_off_a)

        # ---- Architecture B: child first, root after a 32-byte alignment ----
        pack_b = SynthPack(align_fill=b"\xBB")
        child_b = child_payload(b"\x77\x77\x77\x77", 1_700_000_999, b"\xde\xad\xbe\xef")
        child_off_b = pack_b.add_object(2, bytes(child_b), alignment=4, name="child")
        root_b = root_payload(b"\x55\x55\x55\x55", 1_700_000_999, 0x00010002)
        root_off_b = pack_b.add_object(1, bytes(root_b), alignment=32, name="root")
        pack_b.patch_u32(root_off_b + 20, child_off_b)

        return pack_a.package("build-machine-A"), pack_b.package("build-machine-B")

    def test_physically_different_but_semantically_equal(self):
        left, right = self.build_pairs()
        # The raw images really do differ (order, fills, timestamps, offsets).
        self.assertNotEqual(left.data, right.data)
        self.assertNotEqual(left.catalog.get(1).offset, right.catalog.get(1).offset)
        self.assertNotEqual(left.catalog.get(2).offset, right.catalog.get(2).offset)

        report = compare_packages(left, right, ROOT_LAYOUT)

        self.assertTrue(report.equivalent, msg=report.format_text())
        self.assertEqual(report.diffs, [])
        self.assertIsNone(report.first)
        self.assertEqual(report.to_dict()["first_path"], None)

    def test_noise_fields_are_recorded_as_ignored(self):
        left, right = self.build_pairs()
        report = compare_packages(left, right, ROOT_LAYOUT)
        kinds = [item.kind for item in report.ignored]
        self.assertEqual(sorted(kinds), ["padding", "padding", "time", "time"])
        names = {(item.object_id, item.field_name) for item in report.ignored}
        self.assertEqual(
            names,
            {(1, "align"), (1, "built_at"), (2, "pad"), (2, "built_at")},
        )

    def test_text_report_declares_equivalence(self):
        left, right = self.build_pairs()
        report = compare_packages(left, right, ROOT_LAYOUT)
        text = report.format_text()
        self.assertIn("语义等价", text)
        self.assertIn("build-machine-A", text)
        self.assertIn("build-machine-B", text)

    def test_options_can_disable_checks_without_breaking(self):
        left, right = self.build_pairs()
        options = CompareOptions(
            check_catalog_ids=False,
            check_object_size=False,
            check_sharing_topology=False,
        )
        report = compare_packages(left, right, ROOT_LAYOUT, options)
        self.assertTrue(report.equivalent)


if __name__ == "__main__":
    unittest.main()
