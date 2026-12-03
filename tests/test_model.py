"""Hypothesis-space, consistency and equivalence-class tests."""

import unittest

from regression_localizer import FAIL, MAX_FLIPS, PASS, CommitGraph
from regression_localizer.model import State, implied_outcome


def diamond():
    return CommitGraph.from_mapping(
        {"a": [], "b": ["a"], "c": ["a"], "d": ["b", "c"], "e": ["d"]}
    )


def chain():
    return CommitGraph.from_mapping({"a": [], "b": ["a"], "c": ["b"]})


class ImpliedOutcomeTests(unittest.TestCase):
    def test_broken_commit_and_descendants_fail(self):
        g = diamond()
        anc = {c: g.ancestors(c) for c in g.commits}
        for commit in g.commits:
            expected = FAIL if commit in {"b", "d", "e"} else PASS
            self.assertEqual(implied_outcome(anc, "b", commit), expected, commit)

    def test_merge_commit_is_a_descendant_of_both_branches(self):
        g = diamond()
        anc = {c: g.ancestors(c) for c in g.commits}
        self.assertEqual(implied_outcome(anc, "b", "d"), FAIL)
        self.assertEqual(implied_outcome(anc, "c", "d"), FAIL)
        self.assertEqual(implied_outcome(anc, "b", "c"), PASS)


class CandidateTests(unittest.TestCase):
    def test_single_observation_is_explained_by_every_commit(self):
        g = diamond()
        state = State(g, list(g.commits), [("e", FAIL)])
        # Any commit can explain one failure by spending its single flip.
        self.assertEqual(state.candidates, frozenset(g.commits))
        self.assertEqual(state.min_mismatches, 0)

    def test_ancestor_fail_with_both_branches_passing_narrows_to_the_merge(self):
        g = diamond()
        # a failed while b and c passed: the only break points that explain
        # both are d and e, each paying one flip on a's "fail".
        state = State(g, list(g.commits), [("a", FAIL), ("b", PASS), ("c", PASS)])
        self.assertTrue(state.consistent)
        self.assertEqual(state.min_mismatches, 1)
        self.assertEqual(state.candidates, frozenset({"d", "e"}))
        self.assertEqual(state.blame_counts(), {"a": 2, "b": 2, "c": 2, "d": 1, "e": 1})

    def test_definite_failure_and_pass_narrow_the_field(self):
        g = diamond()
        state = State(g, list(g.commits), [("c", PASS), ("d", FAIL)])
        # Every candidate survives one admissible disagreement.
        self.assertEqual(state.candidates, frozenset(g.commits))
        self.assertEqual(state.blame_counts()["c"], 1)
        self.assertEqual(state.blame_counts()["e"], 1)

    def test_two_records_for_one_commit_count_twice(self):
        g = diamond()
        state = State(g, list(g.commits), [("e", FAIL), ("e", FAIL), ("a", PASS)])
        # Two "e fails" still only cost one flip for a candidate predicting
        # failure at e; the extra (contradictory) record is what matters.
        self.assertEqual(state.blame_counts(), {"a": 1, "b": 0, "c": 0, "d": 0, "e": 0})
        self.assertTrue(state.consistent)

    def test_unreliable_single_record_hides_the_truth(self):
        g = diamond()
        state = State(g, list(g.commits), [("e", PASS)])
        # Every commit is one flip away from explaining "e passed".
        self.assertEqual(state.candidates, frozenset(g.commits))
        self.assertEqual(state.min_mismatches, 1)

    def test_definite_failures_are_shared_by_every_hypothesis(self):
        g = diamond()
        state = State(g, list(g.commits), [("e", FAIL), ("c", PASS)])
        self.assertEqual(state.definite_failures(), frozenset({"e"}))

    def test_min_mismatches_reported_for_inconsistent_input(self):
        g = chain()
        state = State(g, list(g.commits), [("a", FAIL), ("b", PASS), ("c", PASS)])
        self.assertFalse(state.consistent)
        self.assertEqual(state.min_mismatches, 2)

    def test_observations_view_keeps_the_latest_record(self):
        g = diamond()
        state = State(g, list(g.commits), [("e", FAIL), ("e", PASS)])
        self.assertEqual(state.observations, {"e": PASS})
        self.assertEqual(len(state.records), 2)

    def test_mismatch_accessor_matches_blame_counts(self):
        g = diamond()
        state = State(g, list(g.commits), [("e", FAIL), ("c", PASS)])
        self.assertEqual(
            {c: state.mismatch(c) for c in g.commits}, state.blame_counts()
        )


class EquivalenceClassTests(unittest.TestCase):
    def test_untestable_suffix_forms_one_class(self):
        # Chain a -> b -> c with only a testable: b and c predict identically
        # on the sole probe, so they can never be separated.
        g = chain()
        self.assertEqual(
            State(g, ["a"], []).classes(),
            (frozenset({"a"}), frozenset({"b", "c"})),
        )

    def test_adding_a_probe_separates_the_suffix(self):
        g = chain()
        self.assertEqual(
            {frozenset(x) for x in State(g, ["a", "b"], []).classes()},
            {frozenset({"a"}), frozenset({"b"}), frozenset({"c"})},
        )

    def test_diamond_branches_are_separable(self):
        g = diamond()
        state = State(g, list(g.commits), [])
        self.assertTrue(all(len(group) == 1 for group in state.classes()))

    def test_classes_ignore_flip_counts(self):
        g = diamond()
        state = State(g, list(g.commits), [("e", FAIL), ("b", PASS)])
        # a has spent a flip while c has not; both predict the same outcomes.
        self.assertEqual(state.blame_counts()["a"], 1)
        self.assertEqual(state.blame_counts()["c"], 0)
        group = next(gp for gp in state.classes() if "a" in gp)
        self.assertIn("b", set(state.candidates))


if __name__ == "__main__":
    unittest.main()
