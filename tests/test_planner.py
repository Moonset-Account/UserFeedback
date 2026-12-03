"""Planner tests: optimality, tie-breaking, statuses and continuation.

Expected values are cross-checked against ``reference.brute_depth``, which
recomputes the minimax depth from the raw definitions.  Any disagreement
between planner and reference is a real bug, so tests assert both the
planner's answer and the equality.
"""

import unittest

import reference

from regression_localizer import FAIL, PASS, CommitGraph, apply, plan_next


def diamond():
    return CommitGraph.from_mapping(
        {"a": [], "b": ["a"], "c": ["a"], "d": ["b", "c"], "e": ["d"]}
    )


def chain(n=5):
    names = [f"c{i}" for i in range(n)]
    mapping = {names[0]: []} | {
        names[i]: [names[i - 1]] for i in range(1, n)
    }
    return CommitGraph.from_mapping(mapping), names


def reference_plan(graph, probes, records):
    """Independent recomputation of (status, probe-or-none, cost)."""
    base = reference.blame(graph, records)
    if not base:
        return "inconsistent", None, None
    if len(base) == 1:
        return "identified", 0, None
    if not reference.separable(graph, probes, sorted(base)):
        return "ambiguous", None, None
    best, picks = None, []
    for probe in sorted(probes):
        worst, usable = 0, True
        for answer in (FAIL, PASS):
            child = reference.blame(graph, records + [(probe, answer)])
            if not child:
                continue  # adversary cannot produce this answer
            if child == base:
                usable = False  # identical state: adversary stalls forever
                break
            worst = max(
                worst,
                reference.brute_depth(graph, probes, records + [(probe, answer)]),
            )
        if not usable:
            continue
        cost = 1 + worst
        if best is None or cost < best:
            best, picks = cost, [probe]
        elif cost == best:
            picks.append(probe)
    return "planned", best, tuple(sorted(picks))


class OptimalityTests(unittest.TestCase):
    def assert_matches_reference(self, graph, probes, records):
        plan = plan_next(graph, probes, records)
        status, cost, ties = reference_plan(graph, probes, records)
        self.assertEqual(plan.status, status, f"{records}: {plan.status} != {status}")
        if status == "planned":
            self.assertEqual(plan.worst_case_runs, cost)
            self.assertEqual(plan.tied_probes, ties)
            self.assertEqual(plan.next_probe, ties[0])
        return plan

    def test_linear_chain_with_a_failing_tip(self):
        g, names = chain(5)
        plan = self.assert_matches_reference(g, names, [("c4", FAIL)])
        self.assertEqual(plan.next_probe, "c0")
        # One record can be wrong either way, so the worst case is large.
        self.assertEqual(int(plan.worst_case_runs), 6)
        self.assertEqual(plan.tied_probes, ("c0", "c1", "c2", "c3"))

    def test_merge_graph_with_a_failing_tip(self):
        g = diamond()
        plan = self.assert_matches_reference(g, list(g.commits), [("e", FAIL)])
        self.assertEqual(plan.next_probe, "b")
        self.assertEqual(int(plan.worst_case_runs), 7)
        self.assertEqual(plan.tied_probes, ("b", "c", "d"))

    def test_merge_graph_with_fail_and_pass(self):
        g = diamond()
        plan = self.assert_matches_reference(
            g, list(g.commits), [("e", FAIL), ("b", PASS)]
        )
        self.assertEqual(plan.next_probe, "b")
        self.assertEqual(int(plan.worst_case_runs), 6)

    def test_single_pass_observation(self):
        g = diamond()
        plan = self.assert_matches_reference(g, list(g.commits), [("e", PASS)])
        self.assertEqual(plan.next_probe, "b")
        self.assertEqual(int(plan.worst_case_runs), 3)

    def test_three_commit_chain_tiny_worst_case(self):
        g, names = chain(3)
        plan = self.assert_matches_reference(
            g, names, [("c0", FAIL), ("c1", PASS)]
        )
        # c0 fail with c1 pass leaves c0 or c2, and one run separates them.
        self.assertEqual(plan.status, "planned")
        self.assertEqual(plan.next_probe, "c0")
        self.assertEqual(int(plan.worst_case_runs), 1)

    def test_tie_break_prefers_the_smallest_name(self):
        g = diamond()
        plan = plan_next(g, list(g.commits), [("e", FAIL)])
        self.assertEqual(plan.next_probe, "b")
        self.assertEqual(plan.tied_probes, ("b", "c", "d"))

    def test_tie_break_is_lexicographic_not_graph_order(self):
        g = CommitGraph.from_mapping(
            {"z": [], "mid": ["z"], "alpha": ["z"], "tip": ["mid", "alpha"]}
        )
        plan = plan_next(g, list(g.commits), [("tip", FAIL)])
        self.assertEqual(plan.next_probe, min(plan.tied_probes))


class StatusTests(unittest.TestCase):
    def test_single_commit_graph_is_identified_without_any_run(self):
        g = CommitGraph.from_mapping({"only": []})
        plan = plan_next(g, ["only"], [])
        self.assertEqual(plan.status, "identified")
        self.assertEqual(plan.candidates, frozenset({"only"}))
        self.assertIsNone(plan.next_probe)
        self.assertEqual(plan.worst_case_runs, 0)

    def test_observations_identifying_one_commit_report_immediately(self):
        g, names = chain(3)
        plan = plan_next(g, names, [("c0", FAIL), ("c2", PASS)])
        self.assertEqual(plan.status, "identified")
        self.assertEqual(plan.candidates, frozenset({"c0"}))

    def test_contradictory_records_are_flagged_inconsistent(self):
        g, names = chain(3)
        plan = plan_next(g, names, [("c0", FAIL), ("c1", PASS), ("c2", PASS)])
        self.assertEqual(plan.status, "inconsistent")
        self.assertFalse(plan.consistent)
        self.assertEqual(plan.min_mismatches, 2)
        self.assertTrue(any("inverted" in note for note in plan.notes))
        self.assertIn("contradict", plan.describe())

    def test_untestable_candidates_are_reported_tied(self):
        g, names = chain(3)
        # Only c0 is rerunnable.  c1 and c2 predict identically on it, but c0
        # itself is still separable, so a probe is recommended and the pair
        # is reported as a permanent tie alongside the recommendation.
        plan = plan_next(g, ["c0"], [])
        self.assertEqual(plan.status, "planned")
        self.assertEqual(plan.next_probe, "c0")
        self.assertEqual(plan.ambiguous_candidates, frozenset({"c1", "c2"}))
        self.assertTrue(any("never be separated" in note for note in plan.notes))

    def test_completely_untestable_set_is_ambiguous(self):
        g, names = chain(3)
        # No rerunnable commit at all: nothing can ever be separated.
        plan = plan_next(g, [], [])
        self.assertEqual(plan.status, "ambiguous")
        self.assertEqual(plan.ambiguous_candidates, frozenset({"c0", "c1", "c2"}))


class ContinuationTests(unittest.TestCase):
    def test_apply_replans_and_never_worsens_the_bound(self):
        g, names = chain(5)
        first = plan_next(g, names, [("c4", FAIL)])
        second = apply(g, names, [("c4", FAIL)], first.next_probe, PASS)
        self.assertLessEqual(second.worst_case_runs, first.worst_case_runs)

    def test_apply_shrinks_the_candidate_set(self):
        g, names = chain(3)
        base = [("c2", FAIL), ("c0", PASS)]
        plan = plan_next(g, names, base)
        self.assertEqual(plan.status, "planned")
        narrowed = apply(g, names, base, "c0", PASS)
        self.assertEqual(narrowed.candidates, frozenset({"c1", "c2"}))
        self.assertEqual(narrowed.blame_counts["c1"], 0)

    def test_apply_accepts_a_retest_of_a_recorded_commit(self):
        g, names = chain(3)
        base = [("c2", FAIL), ("c0", PASS)]
        retest = apply(g, names, base, "c2", PASS)
        # A second record for the same commit costs a second flip.
        self.assertEqual(retest.blame_counts["c2"], 1)
        self.assertIn(retest.status, {"planned", "identified", "ambiguous"})

    def test_apply_rejects_unknown_commit_and_bad_outcome(self):
        g, names = chain(3)
        with self.assertRaises(ValueError):
            apply(g, names, [], "ghost", FAIL)
        with self.assertRaises(ValueError):
            apply(g, names, [], "c0", "unknown")

    def test_observations_may_be_a_mapping_or_records(self):
        g, names = chain(3)
        as_map = plan_next(g, names, {"c2": FAIL})
        as_records = plan_next(g, names, [("c2", FAIL)])
        self.assertEqual(as_map.next_probe, as_records.next_probe)
        self.assertEqual(as_map.worst_case_runs, as_records.worst_case_runs)


class WorstCaseSimulationTests(unittest.TestCase):
    """Drive the planner's own recommended strategy against the adversary."""

    def run_worst_case(self, graph, probes, records):
        """Follow the adversary's worse branch until the plan terminates."""
        path = list(records)
        for _ in range(20):
            plan = plan_next(graph, probes, path)
            if plan.status != "planned":
                return path, plan
            worst_answer, worst_cost = None, -1
            for answer in (FAIL, PASS):
                child = reference.blame(graph, path + [(plan.next_probe, answer)])
                if not child:
                    continue  # adversary cannot answer this way
                cost = plan_next(
                    graph, probes, path + [(plan.next_probe, answer)]
                ).worst_case_runs or 0
                if cost >= worst_cost:
                    worst_answer, worst_cost = answer, cost
            path.append((plan.next_probe, worst_answer))
        raise AssertionError("strategy did not terminate")

    def test_diamond_worst_case_reaches_a_single_commit(self):
        g = diamond()
        probes = list(g.commits)
        start = [("e", FAIL)]
        path, final = self.run_worst_case(g, probes, start)
        self.assertEqual(final.status, "identified")
        self.assertLessEqual(len(path) - len(start), 7)

    def test_chain_worst_case_reaches_a_single_commit(self):
        g, names = chain(5)
        start = [("c4", FAIL)]
        path, final = self.run_worst_case(g, names, start)
        self.assertEqual(final.status, "identified")
        self.assertLessEqual(len(path) - len(start), 6)

    def test_worst_case_never_exceeds_the_advertised_bound(self):
        g, names = chain(4)
        start = [("c3", FAIL)]
        path, final = self.run_worst_case(g, names, start)
        advertised = plan_next(g, names, start).worst_case_runs
        self.assertLessEqual(len(path) - len(start), advertised)


if __name__ == "__main__":
    unittest.main()
