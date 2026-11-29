"""Revocation reviews, including the three-partial-window case."""

import unittest

from helpers import PAGE, config, owner, page_codes, share, win

import isolation_check as ic


def three_partial_windows(device="gpu", owner_name="gpu"):
    """One page covered by three disjoint, partial, writable windows."""
    return config(
        win("left", device, 0, PAGE // 4, write=True),
        win("middle", device, PAGE // 4, PAGE // 2, write=True),
        win("right", device, PAGE // 2, PAGE, write=True),
        owners=(owner(0, 1, owner_name),),
    )


class ThreePartialWindowsTests(unittest.TestCase):
    def test_all_three_map_the_same_page(self):
        report = ic.check_platform(three_partial_windows())
        self.assertEqual(report.page_count, 1)
        page = report.page(0)
        self.assertEqual(
            [m.window for m in page.mappings], ["left", "middle", "right"]
        )
        self.assertTrue(all(m.is_partial for m in page.mappings))
        self.assertEqual(page.effective_flags, "rw")

    def test_partial_coverage_is_accounted_for(self):
        report = ic.check_platform(three_partial_windows())
        page = report.page(0)
        # Each window covers its own quarter; the union fills the page.
        self.assertEqual(
            {m.window: m.covered_bytes for m in page.mappings},
            {"left": PAGE // 4, "middle": PAGE // 4, "right": PAGE // 2},
        )
        self.assertEqual(page.undeclared_bytes, 0)

    def test_page_hash_is_stable_across_the_three_windows(self):
        report = ic.check_platform(three_partial_windows())
        self.assertEqual(
            report.page(0).hash,
            ic.page_identity(0, PAGE),
        )

    def test_revoking_one_of_three_keeps_the_page_writable(self):
        result = ic.revoke_window(three_partial_windows(), "middle")
        self.assertEqual(result.affected_page_indexes, (0,))
        change = result.page_changes[0]
        # The page as a whole stays writable: two writers remain.
        self.assertEqual(change.before_effective_flags, "rw")
        self.assertEqual(change.after_effective_flags, "rw")
        self.assertEqual(change.lost_flags, "-")
        self.assertFalse(change.became_unmapped)
        self.assertEqual(change.after_windows, ("left", "middle", "right"))
        # But the revoked window itself loses its whole grant.
        self.assertEqual(change.revoked_window_before_flags, "rw")
        self.assertEqual(change.revoked_window_after_flags, "-")
        self.assertEqual(change.revoked_window_lost_flags, "rw")
        self.assertIn("middle", result.after.page(0).revoked_windows)

    def test_revocation_only_touches_the_named_window(self):
        result = ic.revoke_window(three_partial_windows(), "middle")
        page = result.after.page(0)
        active = {m.window: m.effective_flags for m in page.active_mappings}
        self.assertEqual(active, {"left": "rw", "right": "rw"})
        inactive = {
            m.window: m.effective_flags
            for m in page.mappings
            if not m.active
        }
        self.assertEqual(inactive, {"middle": "-"})

    def test_revoking_last_writer_leaves_page_read_only(self):
        cfg = config(
            win("reader", "gpu", 0, PAGE // 2, write=False),
            win("writer", "gpu", PAGE // 2, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        result = ic.revoke_window(cfg, "writer")
        change = result.page_changes[0]
        self.assertEqual(change.before_effective_flags, "rw")
        self.assertEqual(change.after_effective_flags, "r")
        self.assertTrue(change.lost_write)
        self.assertFalse(change.lost_read)
        self.assertEqual(change.lost_flags, "w")

    def test_revoking_sole_window_unmaps_page(self):
        cfg = config(
            win("only", "gpu", 0, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        result = ic.revoke_window(cfg, "only")
        change = result.page_changes[0]
        self.assertTrue(change.became_unmapped)
        self.assertEqual(change.after_effective_flags, "-")
        self.assertEqual(result.fully_unmapped_pages, (0,))
        self.assertIn(
            "PAGE_UNMAPPED_AFTER_REVOCATION",
            [f.code for f in result.after.findings],
        )

    def test_partial_page_revocation_only_affects_listed_pages(self):
        cfg = config(
            win("gpu", "gpu", 0, 2 * PAGE, write=True),
            owners=(owner(0, 2, "gpu"),),
        )
        result = ic.revoke_window(cfg, "gpu", pages=[1])
        self.assertEqual(result.affected_page_indexes, (1,))
        self.assertEqual(result.page_changes[0].index, 1)
        self.assertTrue(result.page_changes[0].became_unmapped)
        # Page 0 was not revoked, so it is not in the review at all.
        self.assertEqual(
            [c.index for c in result.page_changes], [1]
        )

    def test_revoking_page_the_window_does_not_map_is_rejected(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            owners=(owner(0, 2, "gpu"),),
        )
        with self.assertRaises(ic.IsolationInputError):
            ic.revoke_window(cfg, "gpu", pages=[1])
        with self.assertRaises(ic.IsolationInputError):
            ic.check_platform(cfg, {"gpu": [1]})

    def test_revoke_rejects_negative_page(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        with self.assertRaises(ic.IsolationInputError):
            ic.revoke_window(cfg, "gpu", pages=[-1])

    def test_three_partial_windows_revoke_owner_keeps_readonly_writer_gone(self):
        cfg = config(
            win("left", "gpu", 0, PAGE // 4, write=False),
            win("middle", "gpu", PAGE // 4, PAGE // 2, write=False),
            win("right", "gpu", PAGE // 2, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        result = ic.revoke_window(cfg, "right")
        change = result.page_changes[0]
        self.assertEqual(change.before_effective_flags, "rw")
        self.assertEqual(change.after_effective_flags, "r")
        self.assertEqual(change.lost_flags, "w")
        self.assertEqual(
            result.after.page(0).permission_for("gpu").effective_flags, "r"
        )
        self.assertEqual(
            [m.effective_flags for m in result.after.page(0).active_mappings],
            ["r", "r"],
        )

    def test_revocation_resolves_a_conflict_and_records_it(self):
        # A foreign edge window spills into npu's page; revoking it removes
        # the excess permission.  The remaining owner is clean.
        cfg = config(
            win("gpu", "gpu", 0, PAGE + 16, write=True),
            owners=(owner(0, 1, "gpu"), owner(PAGE, 1, "npu")),
        )
        result = ic.revoke_window(cfg, "gpu")
        self.assertIn("PAGE_FOREIGN_ACCESS", [f.code for f in result.before.findings])
        self.assertNotIn(
            "PAGE_FOREIGN_ACCESS", [f.code for f in result.after.findings]
        )
        self.assertTrue(
            any(f.code == "PAGE_FOREIGN_ACCESS" for f in result.resolved_findings)
        )
        self.assertTrue(result.after.is_isolated)


class RevocationReviewShapeTests(unittest.TestCase):
    def test_before_and_after_reports_are_both_available(self):
        result = ic.revoke_window(three_partial_windows(), "left")
        self.assertEqual(result.before.page(0).effective_flags, "rw")
        self.assertEqual(result.after.page(0).effective_flags, "rw")
        self.assertEqual(result.window, "left")
        self.assertIsNone(result.revoked_pages)
        self.assertEqual(result.revoked_pages, None)

    def test_affected_indexes_match_mapped_pages(self):
        result = ic.revoke_window(three_partial_windows(), "right")
        self.assertEqual(result.affected_page_indexes, (0,))
        self.assertEqual(len(result.page_changes), 1)

    def test_revocation_on_multi_page_window(self):
        cfg = config(
            win("a", "gpu", 0, PAGE // 2, write=True),
            win("b", "gpu", PAGE // 2, PAGE, write=True),
            win("c", "gpu", PAGE, 3 * PAGE, write=True),
            owners=(owner(0, 3, "gpu"),),
        )
        result = ic.revoke_window(cfg, "c")
        self.assertEqual(result.affected_page_indexes, (1, 2))
        self.assertEqual([c.index for c in result.page_changes], [1, 2])
        self.assertEqual(result.fully_unmapped_pages, (1, 2))
        # Page 0 remains exactly as it was: a and b still cover it.
        self.assertEqual(result.after.page(0).effective_flags, "rw")

    def test_revocation_does_not_change_other_pages_permissions(self):
        before = ic.check_platform(three_partial_windows())
        result = ic.revoke_window(three_partial_windows(), "middle")
        self.assertEqual(
            before.page(0).effective_flags,
            result.after.page(0).effective_flags,
        )


class RevocationAndSharingTests(unittest.TestCase):
    def test_revoking_a_shared_reader_drops_it_from_the_share(self):
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            win("npu", "npu", 0, PAGE, translate=0x200000),
            owners=(owner(0, 1, "gpu"),),
            shares=[share("gpu", 0, PAGE, "camera"), share("npu", 0, PAGE, "camera")],
        )
        before = ic.check_platform(cfg)
        self.assertEqual(before.page(0).shared_devices, ("gpu", "npu"))
        result = ic.revoke_window(cfg, "npu")
        # The frame can no longer be shared with npu: it maps none of it, so
        # the merged agreement collapses to one declaration.
        self.assertIn(
            "SHARE_DEVICE_NOT_MAPPED", [f.code for f in result.after.findings]
        )
        self.assertEqual(result.after.page(0).shared_devices, ())
        self.assertTrue(result.after.page(0).writable)  # gpu still owns/writes

    def test_partial_revocation_breaks_the_frame_wide_share(self):
        cfg = config(
            win("gpu", "gpu", 0, 2 * PAGE, write=True),
            win("npu", "npu", 0, 2 * PAGE, translate=0x200000),
            owners=(owner(0, 2, "gpu"),),
            shares=[
                share("gpu", 0, 2 * PAGE, "camera"),
                share("npu", 0, 2 * PAGE, "camera"),
            ],
        )
        full = ic.check_platform(cfg)
        self.assertEqual(len(full.shares), 1)
        result = ic.revoke_window(cfg, "npu", pages=[0])
        # A share names the whole frame, so losing any page of it means the
        # device no longer covers the frame; the agreement collapses and only
        # the lost page is named.
        self.assertEqual(result.after.shares, ())
        not_mapped = result.after.findings_with("SHARE_DEVICE_NOT_MAPPED")
        self.assertEqual(len(not_mapped), 1)
        self.assertEqual(not_mapped[0].pages, (0,))
        # Page 1 still carries npu's read, unchanged by the revocation.
        self.assertEqual(result.after.page(1).permission_for("npu").effective_flags, "r")


if __name__ == "__main__":
    unittest.main()
