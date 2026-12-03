"""Graph construction, ancestry and validation tests."""

import unittest

from regression_localizer import CommitGraph


class CommitGraphTests(unittest.TestCase):
    def test_ancestors_are_reflexive_and_transitive(self):
        g = CommitGraph.from_mapping(
            {"a": [], "b": ["a"], "c": ["a"], "d": ["b", "c"], "e": ["d"]}
        )
        self.assertEqual(g.ancestors("a"), frozenset({"a"}))
        self.assertEqual(g.ancestors("d"), frozenset({"a", "b", "c", "d"}))
        self.assertEqual(g.ancestors("e"), frozenset({"a", "b", "c", "d", "e"}))

    def test_descendants_include_self(self):
        g = CommitGraph.from_mapping({"a": [], "b": ["a"], "c": ["b"]})
        self.assertEqual(g.descendants("b"), frozenset({"b", "c"}))
        self.assertEqual(g.descendants("c"), frozenset({"c"}))

    def test_commits_are_sorted(self):
        g = CommitGraph.from_mapping({"z": [], "a": ["z"], "m": ["z"]})
        self.assertEqual(g.commits, ("a", "m", "z"))

    def test_unknown_parent_is_rejected(self):
        g = CommitGraph.from_mapping({"a": [], "b": ["ghost"]})
        with self.assertRaises(ValueError):
            g.validate()

    def test_cycle_is_rejected(self):
        g = CommitGraph.from_mapping({"a": ["b"], "b": ["a"]})
        with self.assertRaises(ValueError):
            g.validate()

    def test_duplicate_commit_is_rejected(self):
        g = CommitGraph()
        g.add_commit("a")
        with self.assertRaises(ValueError):
            g.add_commit("a")

    def test_more_than_twelve_commits_is_rejected(self):
        mapping = {f"c{i}": ([] if i == 0 else [f"c{i-1}"]) for i in range(13)}
        g = CommitGraph.from_mapping(mapping)
        with self.assertRaises(ValueError):
            g.validate()

    def test_twelve_commits_is_allowed(self):
        mapping = {f"c{i}": ([] if i == 0 else [f"c{i-1}"]) for i in range(12)}
        CommitGraph.from_mapping(mapping).validate()

    def test_unknown_commit_lookup_raises(self):
        g = CommitGraph.from_mapping({"a": []})
        with self.assertRaises(ValueError):
            g.ancestors("nope")


if __name__ == "__main__":
    unittest.main()
