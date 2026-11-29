"""Model validation and alignment helpers."""

import unittest

from helpers import PAGE, config, owner, share, win

import isolation_check as ic


class PageAlignmentTests(unittest.TestCase):
    def test_exact_window_maps_exactly_its_pages(self):
        window = win("w", "gpu", 0, 3 * PAGE, write=True)
        self.assertEqual(
            ic.mapped_page_indexes(window, PAGE),
            [0, 1, 2],
        )
        self.assertEqual(
            ic.expanded_page_range(window, PAGE), (0, 3 * PAGE)
        )

    def test_unaligned_start_rounds_down_and_unaligned_end_rounds_up(self):
        window = win("w", "gpu", 100, 2 * PAGE + 1)
        self.assertEqual(ic.mapped_page_indexes(window, PAGE), [0, 1, 2])
        self.assertEqual(
            ic.expanded_page_range(window, PAGE), (0, 3 * PAGE)
        )

    def test_window_ending_on_boundary_does_not_spill(self):
        window = win("w", "gpu", PAGE, 2 * PAGE)
        self.assertEqual(ic.mapped_page_indexes(window, PAGE), [1])

    def test_window_ending_one_byte_past_boundary_spills(self):
        window = win("w", "gpu", PAGE, 2 * PAGE + 1)
        self.assertEqual(ic.mapped_page_indexes(window, PAGE), [1, 2])

    def test_window_entirely_inside_one_page_maps_that_page(self):
        window = win("w", "gpu", 10, 20)
        self.assertEqual(ic.mapped_page_indexes(window, PAGE), [0])

    def test_page_identity_is_translation_independent(self):
        self.assertEqual(
            ic.page_identity(0, PAGE), ic.page_identity(0, PAGE)
        )
        self.assertNotEqual(
            ic.page_identity(0, PAGE), ic.page_identity(PAGE, PAGE)
        )
        self.assertNotEqual(ic.page_identity(0, PAGE), ic.page_identity(0, 2 * PAGE))

    def test_page_identity_is_not_the_raw_address(self):
        identity = ic.page_identity(0, PAGE)
        self.assertTrue(identity.startswith("ph-"))
        self.assertNotEqual(identity, "ph-0")
        self.assertNotEqual(identity, "ph-%x" % 0)
        self.assertEqual(len(identity), len("ph-") + 16)

    def test_format_flags_is_canonical(self):
        self.assertEqual(ic.format_flags({"w", "r"}), "rw")
        self.assertEqual(ic.format_flags(["w", "r", "w"]), "rw")
        self.assertEqual(ic.format_flags("r"), "r")
        self.assertEqual(ic.format_flags("w"), "w")
        self.assertEqual(ic.format_flags(set()), "-")

    def test_parse_flags(self):
        self.assertEqual(ic.parse_flags("rw"), frozenset({"r", "w"}))
        self.assertEqual(ic.parse_flags("wr"), frozenset({"r", "w"}))
        self.assertEqual(ic.parse_flags("-"), frozenset())
        with self.assertRaises(ic.IsolationInputError):
            ic.parse_flags("x")
        with self.assertRaises(ic.IsolationInputError):
            ic.parse_flags("rr")

    def test_format_flags_rejects_unknown_flag(self):
        with self.assertRaises(ic.IsolationInputError):
            ic.format_flags({"x"})


class ValidationTests(unittest.TestCase):
    def test_empty_window_rejected(self):
        with self.assertRaises(ic.IsolationInputError):
            win("w", "gpu", 10, 10)

    def test_inverted_window_rejected(self):
        with self.assertRaises(ic.IsolationInputError):
            win("w", "gpu", 20, 10)

    def test_negative_address_rejected(self):
        with self.assertRaises(ic.IsolationInputError):
            win("w", "gpu", -1, 10)

    def test_write_only_window_rejected(self):
        with self.assertRaises(ic.IsolationInputError):
            win("w", "gpu", 0, PAGE, read=False, write=True)

    def test_no_permission_window_rejected(self):
        with self.assertRaises(ic.IsolationInputError):
            win("w", "gpu", 0, PAGE, read=False, write=False)

    def test_duplicate_page_owner_rejected(self):
        with self.assertRaises(ic.IsolationInputError):
            ic.check_platform(
                config(
                    win("w", "gpu", 0, PAGE),
                    owners=(owner(0, 1, "gpu"), owner(0, 1, "npu")),
                )
            )

    def test_same_owner_repeated_is_allowed(self):
        report = ic.check_platform(
            config(
                win("w", "gpu", 0, PAGE),
                owners=(owner(0, 1, "gpu"), owner(0, 1, "gpu")),
            )
        )
        self.assertEqual(report.page(0).owner, "gpu")

    def test_unaligned_page_owner_rejected(self):
        with self.assertRaises(ic.IsolationInputError):
            ic.check_platform(
                config(
                    win("w", "gpu", 0, PAGE),
                    owners=(ic.PageOwner(0, PAGE + 1, "gpu"),),
                )
            )

    def test_non_power_of_two_page_size_rejected(self):
        with self.assertRaises(ic.IsolationInputError):
            ic.PlatformConfig(page_size=4000)

    def test_zero_page_size_rejected(self):
        with self.assertRaises(ic.IsolationInputError):
            ic.PlatformConfig(page_size=0)

    def test_shared_declaration_must_be_read_only(self):
        with self.assertRaises(ic.IsolationInputError):
            share("gpu", 0, PAGE, read_only=False)

    def test_shared_declaration_needs_purpose(self):
        with self.assertRaises(ic.IsolationInputError):
            ic.SharedDeclaration("gpu", 0, PAGE, "")

    def test_unknown_window_revocation_rejected(self):
        cfg = config(win("w", "gpu", 0, PAGE), owners=(owner(0, 1, "gpu"),))
        with self.assertRaises(ic.IsolationInputError):
            ic.revoke_window(cfg, "missing")


if __name__ == "__main__":
    unittest.main()
