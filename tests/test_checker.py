"""Coverage, effective page permissions, and ownership conflicts."""

import unittest

from helpers import PAGE, config, owner, page_codes, win

import isolation_check as ic


class CoverageTests(unittest.TestCase):
    def test_single_window_coverage_is_reported(self):
        cfg = config(
            win("gpu", "gpu", 0, 2 * PAGE, write=True),
            owners=(owner(0, 2, "gpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertEqual(len(report.windows), 1)
        coverage = report.windows[0]
        self.assertEqual(coverage.name, "gpu")
        self.assertEqual((coverage.first_page, coverage.last_page), (0, 1))
        self.assertEqual(coverage.page_count, 2)
        self.assertEqual(coverage.declared_flags, "rw")
        self.assertEqual(coverage.declared_bytes, 2 * PAGE)
        self.assertEqual(coverage.mapped_bytes, 2 * PAGE)

    def test_translation_offsets_do_not_change_coverage(self):
        cfg = config(
            win("flat", "gpu", 0, 2 * PAGE, write=True, translate=0),
            win("high", "gpu", 0, 2 * PAGE, write=True, translate=0x400000),
            owners=(owner(0, 2, "gpu"),),
        )
        report = ic.check_platform(cfg)
        flat, high = report.windows
        self.assertEqual(flat.page_count, high.page_count)
        self.assertEqual(flat.declared_start, high.declared_start)
        self.assertEqual(high.device_range(), (0x400000, 0x400000 + 2 * PAGE))

    def test_page_hashes_differ_across_pages_and_match_across_windows(self):
        cfg = config(
            win("a", "gpu", 0, PAGE, write=True),
            win("b", "gpu", 0, PAGE, write=True, translate=0x1000),
            owners=(owner(0, 1, "gpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertEqual(len(report.pages), 1)
        # Both windows reference the same physical page, hence one identity.
        self.assertEqual(
            {m.window for m in report.page(0).mappings}, {"a", "b"}
        )
        self.assertEqual(report.page_by_address(0).index, 0)
        self.assertEqual(report.page_by_hash(report.page(0).hash).index, 0)

    def test_shared_page_through_two_translations(self):
        cfg = config(
            win("cpu-view", "cpu", 0, PAGE, write=True, translate=0x100000),
            win("gpu-view", "cpu", 0, PAGE, write=True, translate=0x80000000),
            owners=(owner(0, 1, "cpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertTrue(report.is_isolated)
        self.assertEqual(len(report.pages), 1)
        self.assertEqual(report.page(0).owner, "cpu")
        self.assertEqual(
            set(report.page(0).device_flags), {("cpu", "rw")}
        )


class EffectivePermissionTests(unittest.TestCase):
    def test_owner_read_only_page_is_not_writable(self):
        cfg = config(
            win("ro", "gpu", 0, PAGE, read=True, write=False),
            owners=(owner(0, 1, "gpu"),),
        )
        page = ic.check_platform(cfg).page(0)
        self.assertEqual(page.effective_flags, "r")
        self.assertFalse(page.writable)

    def test_owner_read_write_page_is_writable(self):
        cfg = config(
            win("rw", "gpu", 0, PAGE, read=True, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        page = ic.check_platform(cfg).page(0)
        self.assertEqual(page.effective_flags, "rw")
        self.assertTrue(page.writable)

    def test_union_of_two_windows_on_same_page(self):
        cfg = config(
            win("ro", "gpu", 0, PAGE, read=True, write=False),
            win("rw", "gpu", 0, PAGE, read=True, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        page = ic.check_platform(cfg).page(0)
        self.assertEqual(page.effective_flags, "rw")
        self.assertEqual(page.excess_flags, "-")

    def test_foreign_window_produces_excess_permissions(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        report = ic.check_platform(cfg)
        page = report.page(0)
        self.assertEqual(page.effective_flags, "rw")
        self.assertEqual(page.excess_flags, "rw")
        self.assertIn("PAGE_FOREIGN_ACCESS", page_codes(report, 0))
        self.assertIn("PAGE_FOREIGN_WRITE", page_codes(report, 0))
        self.assertFalse(report.is_isolated)

    def test_foreign_read_only_window_still_excess_read(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, write=False),
            owners=(owner(0, 1, "gpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertEqual(report.page(0).excess_flags, "r")
        self.assertNotIn("PAGE_FOREIGN_WRITE", page_codes(report, 0))


class EdgeSpillTests(unittest.TestCase):
    def test_edge_into_neighbour_page_is_reported(self):
        cfg = config(
            # 16 bytes past the end of its own page, into npu's page.
            win("gpu-port", "gpu", 0, PAGE + 16, write=True),
            owners=(owner(0, 1, "gpu"), owner(PAGE, 1, "npu")),
        )
        report = ic.check_platform(cfg)
        self.assertEqual(report.page_count, 2)
        self.assertEqual(report.windows[0].page_count, 2)
        codes = page_codes(report, 1)
        self.assertIn("WINDOW_EDGE_INTO_FOREIGN_PAGE", codes)
        self.assertIn("PAGE_FOREIGN_ACCESS", codes)
        self.assertIn("PAGE_FOREIGN_WRITE", codes)
        self.assertIn("WINDOW_CROSSES_OWNER", codes)
        # The declared window covers only 16 bytes of the neighbour page.
        mapping = [
            m for m in report.page(1).mappings if m.window == "gpu-port"
        ][0]
        self.assertEqual(mapping.covered_bytes, 16)
        self.assertTrue(mapping.is_partial)
        self.assertTrue(mapping.owner_is_foreign)

    def test_edge_spill_in_the_other_direction(self):
        cfg = config(
            # Starts 16 bytes before the owner's page, at the tail of npu's.
            win("gpu-port", "gpu", PAGE - 16, 2 * PAGE, write=True),
            owners=(owner(0, 1, "npu"), owner(PAGE, 1, "gpu")),
        )
        report = ic.check_platform(cfg)
        self.assertIn("WINDOW_EDGE_INTO_FOREIGN_PAGE", page_codes(report, 0))
        self.assertEqual(report.page(0).owner, "npu")

    def test_aligned_window_inside_own_pages_is_clean(self):
        cfg = config(
            win("gpu", "gpu", PAGE, 2 * PAGE, write=True),
            owners=(owner(0, 3, "gpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertTrue(report.is_isolated)
        self.assertEqual(report.codes(), ())

    def test_unaligned_window_within_own_page_only_warns(self):
        cfg = config(
            win("gpu", "gpu", 100, 200, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertTrue(report.is_isolated)
        self.assertIn("WINDOW_EDGE_ROUNDS_OUT", page_codes(report, 0))
        self.assertTrue(all(f.severity == "warning" for f in report.findings))

    def test_window_spanning_two_foreign_pages_reports_both(self):
        cfg = config(
            win("npu", "npu", PAGE // 2, 3 * PAGE - PAGE // 2, write=True),
            owners=(owner(0, 3, "gpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertEqual(report.page_count, 3)
        for index in (0, 1, 2):
            self.assertIn("PAGE_FOREIGN_ACCESS", page_codes(report, index))
        crosses = report.findings_with("WINDOW_CROSSES_OWNER")
        self.assertEqual(len(crosses), 1)
        self.assertEqual(crosses[0].pages, (0, 1, 2))

    def test_adjacent_windows_touching_at_boundary_do_not_overlap(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", PAGE, 2 * PAGE, write=True),
            owners=(owner(0, 1, "gpu"), owner(PAGE, 1, "npu")),
        )
        report = ic.check_platform(cfg)
        self.assertTrue(report.is_isolated)


class OwnershipConflictTests(unittest.TestCase):
    def test_window_covering_unowned_page_is_error(self):
        cfg = config(win("gpu", "gpu", 0, PAGE, write=True))
        report = ic.check_platform(cfg)
        self.assertIn("WINDOW_MAPS_UNOWNED_PAGE", page_codes(report, 0))
        self.assertIn("PAGE_UNOWNED", report.codes())
        self.assertFalse(report.is_isolated)

    def test_two_devices_claiming_same_page_without_share(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        report = ic.check_platform(cfg)
        self.assertFalse(report.is_isolated)
        self.assertIn("WINDOW_FOREIGN_PAGE", report.codes())

    def test_error_and_warning_partition(self):
        cfg = config(
            win("gpu", "gpu", 100, PAGE + 16, write=True),
            owners=(owner(0, 1, "gpu"), owner(PAGE, 1, "npu")),
        )
        report = ic.check_platform(cfg)
        self.assertTrue(report.errors)
        self.assertTrue(report.warnings)
        self.assertIn("WINDOW_EDGE_ROUNDS_OUT", page_codes(report, 0))
        self.assertIn("WINDOW_EDGE_INTO_FOREIGN_PAGE", page_codes(report, 1))
        self.assertEqual(
            len(report.errors) + len(report.warnings)
            + len([f for f in report.findings if f.severity == "info"]),
            len(report.findings),
        )
        self.assertFalse(report.is_isolated)


if __name__ == "__main__":
    unittest.main()
