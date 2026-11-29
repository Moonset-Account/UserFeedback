"""Serialisation, reporting, and the per-device permission view."""

import json
import os
import tempfile
import unittest

from helpers import PAGE, config, owner, share, win

import isolation_check as ic


class DevicePermissionTests(unittest.TestCase):
    def test_owner_device_permission(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        page = ic.check_platform(cfg).page(0)
        permission = page.permission_for("gpu")
        self.assertTrue(permission.is_owner)
        self.assertFalse(permission.is_shared)
        self.assertEqual(permission.effective_flags, "rw")
        self.assertEqual(permission.allowed_flags, "rw")
        self.assertEqual(permission.excess_flags, "-")
        self.assertFalse(permission.is_unauthorised)
        self.assertEqual(permission.windows, ("gpu",))

    def test_foreign_device_permission_is_unauthorised(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        page = ic.check_platform(cfg).page(0)
        npu = page.permission_for("npu")
        self.assertFalse(npu.is_owner)
        self.assertEqual(npu.allowed_flags, "-")
        self.assertEqual(npu.excess_flags, "rw")
        self.assertTrue(npu.is_unauthorised)
        self.assertEqual(page.unauthorised_devices, ("npu",))

    def test_shared_device_is_authorised_for_read_only(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, translate=0x200000),
            owners=(owner(0, 1, "gpu"),),
            shares=[share("gpu", 0, PAGE, "camera"), share("npu", 0, PAGE, "camera")],
        )
        page = ic.check_platform(cfg).page(0)
        npu = page.permission_for("npu")
        self.assertFalse(npu.is_owner)
        self.assertTrue(npu.is_shared)
        self.assertEqual(npu.effective_flags, "r")
        self.assertEqual(npu.allowed_flags, "r")
        self.assertEqual(npu.excess_flags, "-")

    def test_shared_device_that_writes_is_flagged(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, write=True, translate=0x200000),
            owners=(owner(0, 1, "gpu"),),
            shares=[share("gpu", 0, PAGE, "camera"), share("npu", 0, PAGE, "camera")],
        )
        npu = ic.check_platform(cfg).page(0).permission_for("npu")
        self.assertEqual(npu.allowed_flags, "r")
        self.assertEqual(npu.excess_flags, "w")

    def test_permission_for_unmapped_device_raises(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        with self.assertRaises(ic.IsolationInputError):
            ic.check_platform(cfg).page(0).permission_for("npu")


class SerialisationTests(unittest.TestCase):
    def _report(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE + 16, write=True),
            owners=(owner(0, 1, "gpu"), owner(PAGE, 1, "npu")),
        )
        return ic.check_platform(cfg)

    def test_report_to_dict_is_json_serialisable(self):
        payload = self._report().to_dict()
        text = json.dumps(payload)
        restored = json.loads(text)
        self.assertEqual(restored["page_size"], PAGE)
        self.assertEqual(restored["summary"]["pages"], 2)
        self.assertFalse(restored["summary"]["isolated"])

    def test_page_dict_contains_derived_permissions(self):
        page = self._report().to_dict()["pages"][1]
        self.assertEqual(page["owner"], "npu")
        self.assertEqual(page["index"], 1)
        self.assertIn("device_permissions", page)
        self.assertEqual(page["mappings"][0]["window"], "gpu")

    def test_revocation_to_dict(self):
        cfg = config(
            win("a", "gpu", 0, PAGE // 2, write=False),
            win("b", "gpu", PAGE // 2, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        payload = ic.revoke_window(cfg, "b").to_dict()
        json.dumps(payload)
        self.assertEqual(payload["window"], "b")
        # b was the only writer; the page drops to read-only.
        self.assertTrue(payload["page_changes"][0]["lost_write"])
        self.assertEqual(payload["page_changes"][0]["after_effective_flags"], "r")
        self.assertIn("after", payload)

    def test_config_round_trips_through_dict(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True, translate=0x1000),
            owners=(owner(0, 1, "gpu"),),
            shares=[share("gpu", 0, PAGE, "camera")],
        )
        restored = ic.PlatformConfig.from_dict(cfg.to_dict())
        self.assertEqual(restored, cfg)

    def test_config_round_trips_through_json_file(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True, translate=0x1000),
            owners=(owner(0, 1, "gpu"),),
            shares=[share("gpu", 0, PAGE, "camera")],
        )
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        )
        try:
            json.dump(cfg.to_dict(), handle)
            handle.close()
            restored = ic.PlatformConfig.from_json_file(handle.name)
        finally:
            os.unlink(handle.name)
        self.assertEqual(restored, cfg)

    def test_invalid_json_reports_input_error(self):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        )
        try:
            handle.write("{not json")
            handle.close()
            with self.assertRaises(ic.IsolationInputError):
                ic.PlatformConfig.from_json_file(handle.name)
        finally:
            os.unlink(handle.name)

    def test_missing_key_reports_input_error(self):
        with self.assertRaises(ic.IsolationInputError):
            ic.PlatformConfig.from_dict({"windows": []})

    def test_render_text_is_human_readable(self):
        text = self._report().render_text()
        self.assertIn("page_size=4096", text)
        self.assertIn("window gpu[gpu]", text)
        self.assertIn("WINDOW_EDGE_INTO_FOREIGN_PAGE", text)
        self.assertIn("page 1 [4096,8192)", text)


if __name__ == "__main__":
    unittest.main()
