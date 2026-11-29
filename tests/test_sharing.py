"""Read-only sharing merge rules."""

import unittest

from helpers import PAGE, config, owner, page_codes, share, win

import isolation_check as ic


class ShareMergeTests(unittest.TestCase):
    def setUp(self):
        # Frame is physically [0, PAGE), owned by gpu.
        self.owner = owner(0, 1, "gpu")

    def _report(self, shares, windows=None):
        windows = windows or (
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, translate=0x200000),
        )
        return ic.check_platform(
            config(*windows, owners=(self.owner,), shares=shares)
        )

    def test_two_read_only_declarations_same_frame_and_purpose_merge(self):
        report = self._report(
            [share("gpu", 0, PAGE, "camera"), share("npu", 0, PAGE, "camera")]
        )
        self.assertEqual(len(report.shares), 1)
        merged = report.shares[0]
        self.assertEqual(merged.devices, ("gpu", "npu"))
        self.assertEqual(merged.purpose, "camera")
        self.assertEqual(merged.identity, ic.frame_identity(0, PAGE, PAGE))
        self.assertTrue(report.is_isolated)
        self.assertEqual(report.page(0).shared_devices, ("gpu", "npu"))
        self.assertEqual(report.page(0).excess_flags, "-")

    def test_same_frame_different_purpose_does_not_merge(self):
        report = self._report(
            [share("gpu", 0, PAGE, "camera"), share("npu", 0, PAGE, "display")]
        )
        self.assertEqual(report.shares, ())
        # Each side is now alone on its purpose, so neither merges.
        unmergeable = report.findings_with("SHARE_UNMERGEABLE")
        self.assertEqual(len(unmergeable), 2)
        self.assertFalse(report.is_isolated)
        # npu's read is not permitted, so it shows up as excess read.
        self.assertEqual(report.page(0).excess_flags, "r")

    def test_one_device_declaring_two_purposes_is_flagged(self):
        report = self._report(
            [
                share("gpu", 0, PAGE, "camera"),
                share("gpu", 0, PAGE, "display"),
                share("npu", 0, PAGE, "camera"),
            ]
        )
        self.assertIn("SHARE_PURPOSE_MISMATCH", report.codes())
        # The single-purpose camera pair still merges.
        self.assertEqual(len(report.shares), 1)
        self.assertEqual(report.shares[0].purpose, "camera")
        self.assertEqual(report.shares[0].devices, ("gpu", "npu"))

    def test_different_frame_same_purpose_does_not_merge(self):
        cfg = config(
            win("gpu", "gpu", 0, 2 * PAGE, write=True),
            win("npu", "npu", 0, PAGE, translate=0x200000),
            owners=(owner(0, 2, "gpu"),),
            shares=[
                share("gpu", 0, PAGE, "camera"),
                # Same purpose, but the second declaration names a different frame.
                share("npu", PAGE, 2 * PAGE, "camera"),
            ],
        )
        report = ic.check_platform(cfg)
        self.assertEqual(report.shares, ())
        self.assertEqual(
            len(report.findings_with("SHARE_UNMERGEABLE")), 2
        )

    def test_single_declaration_is_unmergeable(self):
        report = self._report([share("gpu", 0, PAGE, "camera")])
        self.assertEqual(report.shares, ())
        self.assertEqual(len(report.findings_with("SHARE_UNMERGEABLE")), 1)
        self.assertFalse(report.is_isolated)

    def test_two_declarations_by_same_device_do_not_merge(self):
        report = self._report(
            [share("gpu", 0, PAGE, "camera"), share("gpu", 0, PAGE, "camera")]
        )
        self.assertEqual(report.shares, ())
        self.assertEqual(len(report.findings_with("SHARE_UNMERGEABLE")), 1)

    def test_three_read_only_declarations_merge_into_one(self):
        report = self._report(
            [
                share("gpu", 0, PAGE, "camera"),
                share("npu", 0, PAGE, "camera"),
                share("isp", 0, PAGE, "camera"),
            ],
            windows=(
                win("gpu", "gpu", 0, PAGE, write=True),
                win("npu", "npu", 0, PAGE, translate=0x200000),
                win("isp", "isp", 0, PAGE, translate=0x400000),
            ),
        )
        self.assertEqual(len(report.shares), 1)
        self.assertEqual(report.shares[0].devices, ("gpu", "isp", "npu"))
        self.assertTrue(report.is_isolated)

    def test_sharing_device_with_write_window_is_rejected(self):
        report = self._report(
            [share("gpu", 0, PAGE, "camera"), share("npu", 0, PAGE, "camera")],
            windows=(
                win("gpu", "gpu", 0, PAGE, write=True),
                win("npu", "npu", 0, PAGE, write=True, translate=0x200000),
            ),
        )
        # The read-only share still merges (same frame, same purpose), but the
        # would-be writer's write is not excused and is reported separately.
        self.assertEqual(len(report.shares), 1)
        self.assertIn("SHARE_DEVICE_WRITABLE", report.codes())
        self.assertEqual(report.page(0).excess_flags, "w")
        self.assertIn("PAGE_FOREIGN_WRITE", page_codes(report, 0))
        self.assertFalse(report.is_isolated)

    def test_sharing_device_without_mapping_is_rejected(self):
        report = self._report(
            [share("gpu", 0, PAGE, "camera"), share("npu", 0, PAGE, "camera")],
            windows=(
                win("gpu", "gpu", 0, PAGE, write=True),
                # npu maps a different physical range entirely.
                win("npu", "npu", 4 * PAGE, 5 * PAGE, translate=0x200000),
            ),
        )
        self.assertEqual(report.shares, ())
        self.assertIn("SHARE_DEVICE_NOT_MAPPED", report.codes())

    def test_share_of_unowned_frame_is_rejected(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, translate=0x200000),
            owners=(),
            shares=[share("gpu", 0, PAGE, "camera"), share("npu", 0, PAGE, "camera")],
        )
        report = ic.check_platform(cfg)
        self.assertEqual(report.shares, ())
        self.assertIn("SHARE_UNOWNED_FRAME", report.codes())

    def test_share_frame_spanning_owners_is_rejected(self):
        cfg = config(
            win("gpu", "gpu", 0, 2 * PAGE, write=True),
            win("npu", "npu", 0, 2 * PAGE, translate=0x200000),
            owners=(owner(0, 1, "gpu"), owner(PAGE, 1, "npu")),
            shares=[
                share("gpu", 0, 2 * PAGE, "camera"),
                share("npu", 0, 2 * PAGE, "camera"),
            ],
        )
        report = ic.check_platform(cfg)
        self.assertEqual(report.shares, ())
        self.assertIn("SHARE_CROSS_OWNER_FRAME", report.codes())

    def test_unaligned_shared_frame_is_rejected(self):
        report = self._report(
            [share("gpu", 0, PAGE, "camera"), share("npu", 0, PAGE, "camera")],
        )
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, translate=0x200000),
            owners=(self.owner,),
            shares=[share("gpu", 0, PAGE + 1, "camera")],
        )
        bad = ic.check_platform(cfg)
        self.assertIn("SHARE_UNALIGNED_FRAME", bad.codes())

    def test_unknown_share_device_is_rejected(self):
        report = self._report(
            [share("gpu", 0, PAGE, "camera"), share("ghost", 0, PAGE, "camera")]
        )
        self.assertIn("SHARE_UNKNOWN_DEVICE", report.codes())
        # Only gpu remains, so the frame is unmergeable too.
        self.assertEqual(report.shares, ())

    def test_overlapping_but_distinct_frames_are_reported(self):
        cfg = config(
            win("gpu", "gpu", 0, 2 * PAGE, write=True),
            win("npu", "npu", PAGE, 3 * PAGE, translate=0x200000),
            owners=(owner(0, 3, "gpu"),),
            shares=[
                # Same purpose, overlapping but not identical frames.
                share("gpu", 0, 2 * PAGE, "camera"),
                share("npu", PAGE, 3 * PAGE, "camera"),
            ],
        )
        report = ic.check_platform(cfg)
        mismatch = report.findings_with("SHARE_FRAME_MISMATCH")
        self.assertEqual(len(mismatch), 1)
        self.assertEqual(mismatch[0].severity, "warning")
        # Different frame identities never merge.
        self.assertEqual(report.shares, ())
        self.assertEqual(len(report.findings_with("SHARE_UNMERGEABLE")), 2)
        self.assertFalse(report.is_isolated)

    def test_distinct_frames_for_distinct_purposes_are_not_overlap_reported(self):
        cfg = config(
            win("gpu", "gpu", 0, 3 * PAGE, write=True),
            win("npu", "npu", 0, 3 * PAGE, translate=0x200000),
            owners=(owner(0, 3, "gpu"),),
            shares=[
                share("gpu", 0, 2 * PAGE, "camera"),
                share("npu", 0, 2 * PAGE, "camera"),
                share("gpu", PAGE, 3 * PAGE, "audio"),
                share("npu", PAGE, 3 * PAGE, "audio"),
            ],
        )
        report = ic.check_platform(cfg)
        # Each purpose has exactly one frame, and each pair merged.
        self.assertEqual(len(report.shares), 2)
        self.assertNotIn("SHARE_FRAME_MISMATCH", report.codes())
        self.assertTrue(report.is_isolated)


class SharePermissionTests(unittest.TestCase):
    def test_share_grants_read_only_never_write(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, write=False, translate=0x200000),
            owners=(owner(0, 1, "gpu"),),
            shares=[share("gpu", 0, PAGE, "camera"), share("npu", 0, PAGE, "camera")],
        )
        report = ic.check_platform(cfg)
        self.assertTrue(report.is_isolated)
        self.assertEqual(report.page(0).effective_flags, "rw")
        self.assertEqual(report.page(0).allowed_flags, "rw")

    def test_frame_identity_uses_physical_not_device_address(self):
        cfg = config(
            win("gpu", "gpu", 2 * PAGE, 3 * PAGE, write=True),
            win("npu", "npu", 2 * PAGE, 3 * PAGE, translate=0xFFFF0000),
            owners=(owner(0, 4, "gpu"),),
            shares=[
                share("gpu", 2 * PAGE, 3 * PAGE, "camera"),
                share("npu", 2 * PAGE, 3 * PAGE, "camera"),
            ],
        )
        report = ic.check_platform(cfg)
        self.assertEqual(len(report.shares), 1)
        self.assertTrue(report.is_isolated)
        self.assertEqual(report.page(2).shared_devices, ("gpu", "npu"))

    def test_share_with_fine_grained_windows_from_one_device(self):
        # npu describes the shared frame with two page-sized windows; the
        # agreement must still merge because their union covers the frame.
        cfg = config(
            win("gpu", "gpu", 0, 2 * PAGE, write=True),
            win("npu-0", "npu", 0, PAGE, translate=0x400000),
            win("npu-1", "npu", PAGE, 2 * PAGE, translate=0x400000),
            owners=(owner(0, 2, "gpu"),),
            shares=[
                share("gpu", 0, 2 * PAGE, "camera"),
                share("npu", 0, 2 * PAGE, "camera"),
            ],
        )
        report = ic.check_platform(cfg)
        self.assertTrue(report.is_isolated)
        self.assertEqual(len(report.shares), 1)
        for index in (0, 1):
            self.assertEqual(report.page(index).shared_devices, ("gpu", "npu"))
            self.assertEqual(report.page(index).excess_flags, "-")

    def test_share_gap_in_fine_windows_is_reported(self):
        cfg = config(
            win("gpu", "gpu", 0, 2 * PAGE, write=True),
            # npu only maps the first page, not the second.
            win("npu-0", "npu", 0, PAGE, translate=0x400000),
            owners=(owner(0, 2, "gpu"),),
            shares=[
                share("gpu", 0, 2 * PAGE, "camera"),
                share("npu", 0, 2 * PAGE, "camera"),
            ],
        )
        report = ic.check_platform(cfg)
        not_mapped = report.findings_with("SHARE_DEVICE_NOT_MAPPED")
        self.assertEqual(len(not_mapped), 1)
        self.assertEqual(not_mapped[0].pages, (1,))
        self.assertEqual(report.shares, ())


if __name__ == "__main__":
    unittest.main()
