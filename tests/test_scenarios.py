"""Integration scenarios built from local, synthetic platform declarations."""

import unittest

from helpers import PAGE, config, owner, page_codes, share, win

import isolation_check as ic


class DifferentGranularityTests(unittest.TestCase):
    """Two devices describe passthrough memory at different granularities."""

    def test_coarse_window_and_fine_windows_on_the_same_memory(self):
        # A display engine declares one large contiguous window; a media block
        # declares the same physical range as four small, page-sized windows.
        coarse = win("display", "display", 0, 4 * PAGE, write=True, translate=0x0)
        fine = [
            win("media-%d" % i, "media", i * PAGE, (i + 1) * PAGE,
                write=True, translate=0x400000)
            for i in range(4)
        ]
        cfg = config(*([coarse] + fine), owners=(owner(0, 4, "display"),))
        report = ic.check_platform(cfg)
        self.assertEqual(report.page_count, 4)
        self.assertEqual(report.windows[0].page_count, 4)
        self.assertTrue(all(w.page_count == 1 for w in report.windows[1:]))
        # Page level result is identical for both descriptions.
        for index in range(4):
            page = report.page(index)
            self.assertEqual(page.effective_flags, "rw")
            self.assertEqual(
                {m.window for m in page.mappings},
                {"display", "media-%d" % index},
            )
            self.assertTrue(page.permission_for("media").is_unauthorised)

    def test_fine_windows_can_be_owned_by_their_device_while_coarse_is_clean(self):
        cfg = config(
            win("display", "display", 0, 4 * PAGE, write=True),
            win("media-0", "media", 0, PAGE, write=True, translate=0x400000),
            win("media-1", "media", PAGE, 2 * PAGE, write=True, translate=0x400000),
            owners=(owner(0, 2, "display"), owner(2 * PAGE, 2, "media")),
        )
        report = ic.check_platform(cfg)
        # display crosses into media's two pages.
        self.assertIn("WINDOW_CROSSES_OWNER", report.codes())
        self.assertIn("PAGE_FOREIGN_ACCESS", page_codes(report, 2))
        self.assertIn("PAGE_FOREIGN_ACCESS", page_codes(report, 3))


class SameMemoryTwoAddressWindowsTests(unittest.TestCase):
    def test_same_physical_page_via_two_address_windows(self):
        cfg = config(
            win("low", "cpu", 2 * PAGE, 3 * PAGE, translate=0x0),
            win("high", "cpu", 2 * PAGE, 3 * PAGE, translate=0xFFFF0000),
            owners=(owner(0, 4, "cpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertEqual(report.page_count, 1)
        page = report.page(2)
        self.assertEqual(len(page.mappings), 2)
        self.assertEqual(
            {m.device_range for m in page.mappings},
            {(2 * PAGE, 3 * PAGE), (2 * PAGE + 0xFFFF0000, 3 * PAGE + 0xFFFF0000)},
        )
        # Both windows belong to the same device, so there is no foreign access.
        self.assertTrue(report.is_isolated)
        self.assertEqual(page.permission_for("cpu").windows, ("high", "low"))

    def test_two_address_windows_with_different_permissions(self):
        cfg = config(
            win("ro-view", "cpu", 0, PAGE, write=False, translate=0x0),
            win("rw-view", "cpu", 0, PAGE, write=True, translate=0x100000),
            owners=(owner(0, 1, "cpu"),),
        )
        page = ic.check_platform(cfg).page(0)
        self.assertEqual(page.effective_flags, "rw")
        self.assertEqual(
            [p.effective_flags for p in page.device_permissions], ["rw"]
        )
        self.assertEqual(
            page.permission_for("cpu").windows, ("ro-view", "rw-view")
        )

    def test_two_devices_alias_same_page_without_share_is_a_conflict(self):
        cfg = config(
            win("cpu", "cpu", 0, PAGE, translate=0x0),
            win("dma", "dma", 0, PAGE, translate=0x200000),
            owners=(owner(0, 1, "cpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertIn("WINDOW_FOREIGN_PAGE", report.codes())
        self.assertIn("PAGE_FOREIGN_ACCESS", report.codes())
        self.assertEqual(
            set(report.page(0).unauthorised_devices), {"dma"}
        )

    def test_two_devices_alias_same_page_with_share_is_clean(self):
        cfg = config(
            win("cpu", "cpu", 0, PAGE, write=True, translate=0x0),
            win("dma", "dma", 0, PAGE, translate=0x200000),
            owners=(owner(0, 1, "cpu"),),
            shares=[share("cpu", 0, PAGE, "dma"), share("dma", 0, PAGE, "dma")],
        )
        report = ic.check_platform(cfg)
        self.assertTrue(report.is_isolated)
        self.assertEqual(report.page(0).shared_devices, ("cpu", "dma"))


class MixedScenarioTests(unittest.TestCase):
    def test_full_platform_with_conflict_and_share(self):
        cfg = config(
            # gpu owns three pages and maps them read-write.
            win("gpu", "gpu", 0, 3 * PAGE, write=True),
            # display maps page 0 read-only under a share.
            win("display", "display", 0, PAGE, write=False),
            # isp takes a whole foreign page and spills 8 bytes into the next.
            win("isp", "isp", PAGE, 2 * PAGE + 8, write=True),
            owners=(
                owner(0, 1, "gpu"),
                owner(PAGE, 1, "gpu"),
                owner(2 * PAGE, 1, "gpu"),
            ),
            shares=[
                share("gpu", 0, PAGE, "display"),
                share("display", 0, PAGE, "display"),
            ],
        )
        report = ic.check_platform(cfg)
        self.assertFalse(report.is_isolated)
        # page 0: shared read-only, no excess.
        self.assertEqual(report.page(0).excess_flags, "-")
        self.assertEqual(report.page(0).shared_devices, ("display", "gpu"))
        # page 1: isp maps the whole foreign page.
        self.assertIn("WINDOW_FOREIGN_PAGE", page_codes(report, 1))
        self.assertIn("PAGE_FOREIGN_WRITE", page_codes(report, 1))
        # page 2: only the 8-byte spill reaches it.
        self.assertIn("WINDOW_EDGE_INTO_FOREIGN_PAGE", page_codes(report, 2))
        spill = [
            m for m in report.page(2).mappings if m.window == "isp"
        ][0]
        self.assertEqual(spill.covered_bytes, 8)

    def test_report_codes_are_sorted_and_deduplicated(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertEqual(list(report.codes()), sorted(report.codes()))
        keys = [f.key() for f in report.findings]
        self.assertEqual(len(keys), len(set(keys)))


if __name__ == "__main__":
    unittest.main()
