"""Tests for exact minimisation: sharing, alternates, cycles, independence."""

from __future__ import annotations

import unittest

from proof_trimmer import trim, verify_result

from support import brute_force, build_graph, make_package, make_version


def _check_solution(test: unittest.TestCase, graph, result, version="v"):
    test.assertTrue(result.feasible)
    verify_result(graph, version, result)
    expected_size, _ = brute_force(graph, version, result.ceiling)
    test.assertIsNotNone(expected_size)
    test.assertEqual(result.total_size, expected_size)


class SharedPrerequisiteTests(unittest.TestCase):
    def test_shared_prerequisite_is_paid_for_once(self):
        graph = build_graph(
            [
                make_package("base", 60, institution="hq"),
                make_package("a", 10, institution="a", covers=["c1"],
                             prereqs=["base"]),
                make_package("b", 10, institution="b", covers=["c1"],
                             prereqs=["base"]),
                # Two independent lone packages that would cost 80+80 = 160:
                # sharing the 60-cost base (80 total) is strictly cheaper.
                make_package("x", 80, institution="x", covers=["c1"]),
                make_package("y", 80, institution="y", covers=["c1"]),
            ],
            [make_version("v", ["c1"], {"c1": 2})],
        )
        result = trim(graph, "v", "public")
        _check_solution(self, graph, result)
        self.assertEqual(set(result.selection), {"base", "a", "b"})
        self.assertEqual(result.total_size, 80)

    def test_deep_prerequisite_chain_included(self):
        graph = build_graph(
            [
                make_package("root", 5),
                make_package("mid", 5, prereqs=["root"]),
                make_package("leaf", 5, covers=["c"], prereqs=["mid"]),
            ],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(result.selection, ("leaf", "mid", "root"))
        self.assertEqual(result.total_size, 15)
        _check_solution(self, graph, result)


class AlternateWitnessTests(unittest.TestCase):
    def test_picks_cheapest_alternate(self):
        graph = build_graph(
            [
                make_package("a", 9, institution="a", covers=["c"]),
                make_package("b", 3, institution="b", covers=["c"]),
                make_package("c", 7, institution="c", covers=["c"]),
            ],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(result.selection, ("b",))
        _check_solution(self, graph, result)

    def test_independence_forces_a_second_witness(self):
        graph = build_graph(
            [
                make_package("a1", 1, institution="a", covers=["c"]),
                make_package("a2", 1, institution="a", covers=["c"]),
                make_package("b1", 50, institution="b", covers=["c"]),
            ],
            [make_version("v", ["c"], {"c": 2})],
        )
        result = trim(graph, "v", "public")
        # Two witnesses from institution a are still one independent group.
        self.assertEqual(set(result.selection), {"a1", "b1"})
        _check_solution(self, graph, result)

    def test_grouped_institutions_do_not_count_as_independent(self):
        graph = build_graph(
            [
                make_package("a1", 1, institution="a", covers=["c"]),
                make_package("a2", 1, institution="a", covers=["c"]),
                make_package("b1", 1, institution="b", covers=["c"]),
            ],
            [make_version("v", ["c"], {"c": 2})],
            groups={"joint": ["a", "b"]},
        )
        result = trim(graph, "v", "public")
        # No two groups exist at all -> infeasible.
        self.assertFalse(result.feasible)
        self.assertEqual([g.check for g in result.gaps], ["c"])


class CycleTests(unittest.TestCase):
    def test_two_node_cycle_closure_terminates(self):
        graph = build_graph(
            [
                make_package("a", 3, institution="a", covers=["c"], prereqs=["b"]),
                make_package("b", 4, institution="b", prereqs=["a"]),
                make_package("z", 100, institution="z", covers=["c"]),
            ],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(result.selection, ("a", "b"))
        self.assertEqual(result.total_size, 7)
        _check_solution(self, graph, result)

    def test_self_loop_is_satisfied_by_itself(self):
        graph = build_graph(
            [
                make_package("a", 2, institution="a", covers=["c"], prereqs=["a"]),
            ],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(result.selection, ("a",))
        verify_result(graph, "v", result)
        _check_solution(self, graph, result)

    def test_cycle_plus_shared_base(self):
        graph = build_graph(
            [
                make_package("base", 10, institution="hq"),
                make_package("a", 1, institution="a", covers=["c"],
                             prereqs=["b", "base"]),
                make_package("b", 1, institution="b", prereqs=["a"]),
                make_package("z", 40, institution="z", covers=["c"]),
            ],
            [make_version("v", ["c"])],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(set(result.selection), {"a", "b", "base"})
        _check_solution(self, graph, result)


class MultiCheckTests(unittest.TestCase):
    def test_one_package_covers_two_checks_efficiently(self):
        graph = build_graph(
            [
                make_package("both", 5, institution="a", covers=["c1", "c2"]),
                make_package("only1", 3, institution="a", covers=["c1"]),
                make_package("only2", 3, institution="a", covers=["c2"]),
            ],
            [make_version("v", ["c1", "c2"])],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(result.selection, ("both",))
        _check_solution(self, graph, result)

    def test_two_checks_prefer_separate_cheap_packages(self):
        graph = build_graph(
            [
                make_package("both", 20, institution="a", covers=["c1", "c2"]),
                make_package("only1", 3, institution="a", covers=["c1"]),
                make_package("only2", 3, institution="b", covers=["c2"]),
            ],
            [make_version("v", ["c1", "c2"])],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(set(result.selection), {"only1", "only2"})
        _check_solution(self, graph, result)

    def test_prerequisite_shared_between_two_checks_is_paid_once(self):
        graph = build_graph(
            [
                make_package("base", 7, institution="hq"),
                make_package("p1", 1, institution="a", covers=["c1"],
                             prereqs=["base"]),
                make_package("p2", 1, institution="b", covers=["c2"],
                             prereqs=["base"]),
            ],
            [make_version("v", ["c1", "c2"])],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(set(result.selection), {"base", "p1", "p2"})
        self.assertEqual(result.total_size, 9)
        _check_solution(self, graph, result)

    def test_shared_cheapest_candidate_serves_two_checks(self):
        graph = build_graph(
            [
                make_package("both", 5, institution="a", covers=["c1", "c2"]),
                make_package("o1", 9, institution="b", covers=["c1"]),
                make_package("o2", 9, institution="c", covers=["c2"]),
            ],
            [make_version("v", ["c1", "c2"])],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(result.selection, ("both",))
        _check_solution(self, graph, result)


class WitnessReportingTests(unittest.TestCase):
    def test_witnesses_are_independent_and_sufficient(self):
        graph = build_graph(
            [
                make_package("a1", 1, institution="a", covers=["c"]),
                make_package("a2", 1, institution="a", covers=["c"]),
                make_package("b1", 1, institution="b", covers=["c"]),
                make_package("c1", 1, institution="c", covers=["c"]),
            ],
            [make_version("v", ["c"], {"c": 2})],
        )
        result = trim(graph, "v", "public")
        witnesses = result.witnesses["c"]
        self.assertEqual(len(witnesses), 2)
        self.assertEqual(len({w.group for w in witnesses}), 2)
        # The reported witnesses must be the packages the reader can follow.
        self.assertTrue({w.package for w in witnesses} <= set(result.selection))

    def test_reports_more_than_two_witnesses_when_required(self):
        graph = build_graph(
            [
                make_package("a", 1, institution="a", covers=["c"]),
                make_package("b", 1, institution="b", covers=["c"]),
                make_package("d", 1, institution="d", covers=["c"]),
            ],
            [make_version("v", ["c"], {"c": 3})],
        )
        result = trim(graph, "v", "public")
        self.assertEqual(len(result.witnesses["c"]), 3)


if __name__ == "__main__":
    unittest.main()
