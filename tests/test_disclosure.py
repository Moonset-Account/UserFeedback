"""Tests for the disclosure ladder and its interaction with selection."""

from __future__ import annotations

import unittest

from proof_trimmer import DISCLOSURE_ORDER, DISCLOSURE_RANK, TrimmingError, trim
from proof_trimmer.disclosure import exported_level, is_exportable

from support import build_graph, make_package, make_version


class DisclosureOrderTests(unittest.TestCase):
    def test_order_is_strictly_increasing(self):
        self.assertEqual(list(DISCLOSURE_ORDER), ["public", "partner", "internal"])
        self.assertEqual(
            [DISCLOSURE_RANK[lvl] for lvl in DISCLOSURE_ORDER], [0, 1, 2]
        )

    def test_exportable_respects_ceiling(self):
        self.assertTrue(is_exportable("public", "public"))
        self.assertFalse(is_exportable("partner", "public"))
        self.assertTrue(is_exportable("partner", "partner"))
        self.assertFalse(is_exportable("internal", "partner"))
        self.assertTrue(is_exportable("internal", "internal"))

    def test_exported_level_never_exceeds_package_level(self):
        self.assertEqual(exported_level("public", "internal"), "public")
        self.assertEqual(exported_level("internal", "partner"), "partner")

    def test_unknown_ceiling_rejected(self):
        graph = build_graph(
            [make_package("p", 1, covers=["c"])], [make_version("v", ["c"])]
        )
        with self.assertRaisesRegex(TrimmingError, "ceiling"):
            trim(graph, "v", "secret")


class CeilingSelectionTests(unittest.TestCase):
    def _graph(self):
        # Cheap internal witness exists but is not exportable at a partner
        # ceiling; the partner-level witness must be chosen instead.
        return build_graph(
            [
                make_package("internal-w", 1, institution="a", covers=["c"],
                             disclosure="internal"),
                make_package("partner-w", 10, institution="b", covers=["c"],
                             disclosure="partner"),
                make_package("public-w", 50, institution="c", covers=["c"],
                             disclosure="public"),
            ],
            [make_version("v", ["c"])],
        )

    def test_picks_cheapest_exportable_witness(self):
        result = trim(self._graph(), "v", "partner")
        self.assertTrue(result.feasible)
        self.assertEqual(result.selection, ("partner-w",))
        self.assertEqual(result.total_size, 10)

    def test_public_ceiling_skips_partner_and_internal(self):
        result = trim(self._graph(), "v", "public")
        self.assertTrue(result.feasible)
        self.assertEqual(result.selection, ("public-w",))

    def test_internal_ceiling_can_use_the_cheap_witness(self):
        result = trim(self._graph(), "v", "internal")
        self.assertTrue(result.feasible)
        self.assertEqual(result.selection, ("internal-w",))

    def test_prerequisite_above_ceiling_blocks_a_cheap_witness(self):
        graph = build_graph(
            [
                make_package("cheap", 1, institution="a", covers=["c"],
                             prereqs=["secret-base"], disclosure="public"),
                make_package("secret-base", 1, institution="a",
                             disclosure="internal"),
                make_package("fallback", 20, institution="b", covers=["c"]),
            ],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "partner")
        self.assertTrue(result.feasible)
        self.assertEqual(result.selection, ("fallback",))


if __name__ == "__main__":
    unittest.main()
