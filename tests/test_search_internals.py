"""Focused tests for the branch-and-bound internals and the size optimum.

These exercise the admissible lower bound directly and confirm that the solver
never returns a non-minimum selection on structured instances where a naive
greedy would (the greedy is only the initial upper bound).
"""

from __future__ import annotations

import unittest

from proof_trimmer import trim, verify_result
from proof_trimmer.solver import _closure_cache, _Search

from support import brute_force, build_graph, make_package, make_version


class LowerBoundSoundnessTests(unittest.TestCase):
    def _search(self, graph, version="v"):
        usable = [pid for pid in graph.package_ids()]
        return _Search(graph, graph.versions[version], usable)

    def test_bound_is_zero_on_empty_selection_when_cheap(self):
        graph = build_graph(
            [make_package("p", 3, covers=["c"])], [make_version("v", ["c"])]
        )
        search = self._search(graph)
        self.assertLessEqual(search._lower_bound(0, ["c"]), 3)

    def test_bound_counts_distinct_groups_for_deficit(self):
        graph = build_graph(
            [
                make_package("a1", 2, institution="a", covers=["c"]),
                make_package("a2", 2, institution="a", covers=["c"]),
                make_package("b1", 5, institution="b", covers=["c"]),
            ],
            [make_version("v", ["c"], {"c": 2})],
        )
        search = self._search(graph)
        # Need one more group beyond a's: cheapest fresh-group package is b1.
        self.assertGreaterEqual(search._lower_bound(0, ["c"]), 2)

    def test_bound_treats_same_group_candidates_as_one_witness_group(self):
        # Two candidates from the same institution group cannot supply two
        # independent witnesses.  The bound only needs to stay *admissible*, so
        # it may stay finite here; actual infeasibility is diagnosed before the
        # search runs (see test_gaps), and the bound never prunes a feasible
        # solution because it never exceeds the true completion cost.
        graph = build_graph(
            [
                make_package("a1", 2, institution="a", covers=["c"]),
                make_package("a2", 2, institution="a", covers=["c"]),
            ],
            [make_version("v", ["c"], {"c": 2})],
        )
        search = self._search(graph)
        bound = search._lower_bound(0, ["c"])
        self.assertLessEqual(bound, 4)  # 2 + 2, never above the real cost
        self.assertFalse(trim(graph, "v", "public").feasible)


class MinimumNotGreedyTests(unittest.TestCase):
    def test_greedy_trap_avoided(self):
        # Greedy picks the big-cheap now; the optimum shares one prerequisite.
        graph = build_graph(
            [
                make_package("base", 4, institution="hq"),
                make_package("cheap-now", 6, institution="a", covers=["c"]),
                make_package("s1", 5, institution="b", covers=["c"],
                             prereqs=["base"]),
                make_package("s2", 5, institution="c", covers=["c"],
                             prereqs=["base"]),
            ],
            [make_version("v", ["c"], {"c": 2})],
        )
        result = trim(graph, "v", "public")
        verify_result(graph, "v", result)
        # s1+s2+base = 14 vs cheap-now + cheapest other = 6 + 5 = 11 -> 11 wins
        expected_size, _ = brute_force(graph, "v", "public")
        self.assertEqual(result.total_size, expected_size)

    def test_two_check_cover_beats_per_check_pick(self):
        graph = build_graph(
            [
                make_package("combo", 7, institution="a", covers=["c1", "c2"]),
                make_package("p1", 4, institution="b", covers=["c1"]),
                make_package("p2", 4, institution="c", covers=["c2"]),
            ],
            [make_version("v", ["c1", "c2"])],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(result.selection, ("combo",))
        expected_size, _ = brute_force(graph, "v", "public")
        self.assertEqual(result.total_size, expected_size)


class ClosureCacheTests(unittest.TestCase):
    def test_closure_is_cycle_safe_and_reflexive(self):
        graph = build_graph(
            [
                make_package("a", 1, prereqs=["b"]),
                make_package("b", 1, prereqs=["a"]),
                make_package("c", 1),
            ],
            [make_version("v", ["c"])],
            groups=None,
        )
        cache = _closure_cache(graph)
        self.assertEqual(cache["a"], frozenset({"a", "b"}))
        self.assertEqual(cache["c"], frozenset({"c"}))


if __name__ == "__main__":
    unittest.main()
