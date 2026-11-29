"""Tests for infeasible closures: uncovered checks and blocking references."""

from __future__ import annotations

import unittest

from proof_trimmer import trim

from support import build_graph, make_package, make_version


class GapReportingTests(unittest.TestCase):
    def test_no_covering_package_reports_empty_candidates(self):
        graph = build_graph(
            [make_package("unrelated", 1, institution="a", covers=["other"])],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "public")
        self.assertFalse(result.feasible)
        (gap,) = result.gaps
        self.assertEqual(gap.check, "c")
        self.assertEqual(gap.blocked_candidates, ())
        self.assertIn("no package covers", gap.reason)

    def test_ceiling_blocks_every_witness(self):
        graph = build_graph(
            [
                make_package("a", 1, institution="a", covers=["c"],
                             disclosure="internal"),
                make_package("b", 2, institution="b", covers=["c"],
                             disclosure="partner"),
            ],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "public")
        self.assertFalse(result.feasible)
        (gap,) = result.gaps
        self.assertEqual({c.package for c in gap.blocked_candidates}, {"a", "b"})
        for candidate in gap.blocked_candidates:
            self.assertTrue(candidate.adds_independent_group)

    def test_prerequisite_gap_names_the_blocking_reference(self):
        graph = build_graph(
            [
                make_package("witness", 1, institution="a", covers=["c"],
                             prereqs=["hidden"], disclosure="public"),
                make_package("hidden", 1, institution="hq",
                             disclosure="internal"),
            ],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "partner")
        self.assertFalse(result.feasible)
        (gap,) = result.gaps
        (candidate,) = gap.blocked_candidates
        self.assertEqual(candidate.package, "witness")
        self.assertEqual(candidate.blocking_package, "hidden")
        self.assertEqual(candidate.blocking_disclosure, "internal")
        self.assertEqual(candidate.path, ("witness", "hidden"))

    def test_shortest_blocking_path_reported(self):
        graph = build_graph(
            [
                make_package("w", 1, institution="a", covers=["c"],
                             prereqs=["long", "short"]),
                make_package("long", 1, prereqs=["mid"]),
                make_package("mid", 1, prereqs=["hidden"]),
                make_package("short", 1, prereqs=["hidden"]),
                make_package("hidden", 1, disclosure="internal"),
            ],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "public")
        (gap,) = result.gaps
        (candidate,) = gap.blocked_candidates
        self.assertEqual(candidate.path, ("w", "short", "hidden"))

    def test_independence_shortfall_reports_available_groups(self):
        graph = build_graph(
            [
                make_package("a1", 1, institution="a", covers=["c"]),
                make_package("a2", 1, institution="a", covers=["c"]),
                make_package("b-blocked", 1, institution="b", covers=["c"],
                             disclosure="internal"),
            ],
            [make_version("v", ["c"], {"c": 2})],
        )
        result = trim(graph, "v", "partner")
        self.assertFalse(result.feasible)
        (gap,) = result.gaps
        self.assertEqual(gap.available_groups, ("solo:a",))
        self.assertEqual(gap.required_witnesses, 2)
        (blocked,) = gap.blocked_candidates
        self.assertEqual(blocked.package, "b-blocked")
        self.assertTrue(blocked.adds_independent_group)

    def test_multiple_checks_each_reported(self):
        graph = build_graph(
            [
                make_package("a", 1, institution="a", covers=["c1"]),
            ],
            [make_version("v", ["c1", "c2"])],
        )
        result = trim(graph, "v", "public")
        self.assertFalse(result.feasible)
        self.assertEqual(sorted(g.check for g in result.gaps), ["c2"])

    def test_infeasible_result_has_empty_selection(self):
        graph = build_graph(
            [make_package("a", 1, institution="a", covers=["c"],
                          disclosure="internal")],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "public")
        self.assertFalse(result.feasible)
        self.assertEqual(result.selection, ())
        self.assertEqual(result.total_size, 0)
        self.assertEqual(result.witnesses, {})

    def test_gap_dict_is_json_friendly(self):
        graph = build_graph(
            [make_package("a", 1, institution="a", covers=["c"],
                          disclosure="internal")],
            [make_version("v", ["c"])],
        )
        payload = trim(graph, "v", "public").as_dict()
        self.assertFalse(payload["feasible"])
        (gap,) = payload["gaps"]
        self.assertEqual(gap["check"], "c")
        self.assertIsInstance(gap["blocked_candidates"], list)


class VersionLookupTests(unittest.TestCase):
    def test_unknown_version_is_an_error_not_a_gap(self):
        graph = build_graph(
            [make_package("a", 1, covers=["c"])], [make_version("v", ["c"])]
        )
        with self.assertRaisesRegex(Exception, "unknown version"):
            trim(graph, "nope", "public")


if __name__ == "__main__":
    unittest.main()
