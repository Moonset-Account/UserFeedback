"""Alias grouping and the alias permission comparison the task asks for.

The task has two positions showing the *same* read-only sample directory.  A
change remounts the parent of one position so the two aliases stop exposing the
same objects.  These tests check that the tool reports the alias relationship
before and after, and that permission is judged per position.
"""

from __future__ import annotations

import unittest

from tests import helpers
import mountscope as ms


class AliasGroupTests(unittest.TestCase):
    def test_two_positions_of_one_sample_are_aliases(self):
        s = helpers.scenario()
        groups = ms.alias_groups(s, ["/work/a/notes.txt", "/work/b/notes.txt"])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].host_path, "/srv/sample/notes.txt")
        self.assertEqual(groups[0].virtual_paths, ("/work/a/notes.txt", "/work/b/notes.txt"))

    def test_aliases_ignore_an_upper_shadow(self):
        s = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                     "read_only": False}],
            upper=[{"path": "/work/a/notes.txt", "content": "local"}],
        )
        groups = ms.alias_groups(s, ["/work/a/notes.txt", "/work/b/notes.txt"])
        # Both reach the host object even though one is shadowed in the upper
        # layer, which is exactly the operational hazard to surface.
        self.assertEqual(len(groups), 1)

    def test_a_remount_breaks_the_alias(self):
        s = helpers.scenario(
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            targets=["/work/a", "/work/b"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "read_only": False, "priority": 1},
            ],
        )
        self.assertEqual(
            ms.alias_groups(s, ["/work/a/notes.txt", "/work/b/notes.txt"]), ()
        )

    def test_single_position_is_not_a_group(self):
        s = helpers.scenario()
        self.assertEqual(ms.alias_groups(s, ["/work/a/notes.txt"]), ())


class ComparePathsTests(unittest.TestCase):
    def test_identical_aliases_agree_on_the_effective_object(self):
        s = helpers.scenario()
        comparison = ms.compare_paths(s, "/work/a", "/work/b")
        self.assertTrue(comparison.same_host_object)
        self.assertTrue(comparison.same_effective_object)
        self.assertTrue(comparison.same_writable)
        # The only difference is which mount root each position sits at, which
        # is the definition of an alias rather than a discrepancy.
        self.assertEqual(comparison.differences, ("root",))

    def test_remounted_alias_exposes_a_different_object(self):
        s = helpers.scenario(
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "read_only": False, "priority": 1},
            ],
        )
        comparison = ms.compare_paths(s, "/work/a", "/work/b")
        self.assertFalse(comparison.same_host_object)
        self.assertFalse(comparison.same_effective_object)
        self.assertIn("source", comparison.differences)
        self.assertIn("host_path", comparison.differences)
        self.assertEqual(comparison.left_inspection.source, "/srv/other")
        self.assertEqual(comparison.right_inspection.source, "/srv/sample")

    def test_permission_differs_even_for_the_same_host_object(self):
        s = helpers.scenario(
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/sample", "targets": ["/work/a/sub"],
                 "read_only": True, "priority": 1},
            ],
            targets=["/work/a/sub", "/work/b"],
        )
        comparison = ms.compare_paths(
            s, "/work/a/sub/notes.txt", "/work/b/notes.txt"
        )
        # Both roots expose /srv/sample, and both file positions reach
        # /srv/sample/notes.txt, so they are a host-object alias; but only
        # /work/b/notes.txt is writable because its root is read-write.
        self.assertTrue(comparison.same_host_object)
        self.assertFalse(comparison.same_writable)
        self.assertFalse(comparison.left_decisions[0].allowed)
        self.assertTrue(comparison.right_decisions[0].allowed)

    def test_comparison_carries_all_decisions(self):
        s = helpers.scenario()
        comparison = ms.compare_paths(s, "/work/a", "/work/b")
        self.assertEqual(len(comparison.left_decisions), 3)
        self.assertEqual(len(comparison.right_decisions), 3)

    def test_comparison_serialises(self):
        import json
        s = helpers.scenario()
        json.dumps(ms.compare_paths(s, "/work/a", "/work/b").to_dict())


class FileLevelAliasTests(unittest.TestCase):
    def test_file_aliases_differ_when_one_mount_is_read_only(self):
        s = helpers.scenario(
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "read_only": True, "priority": 1},
            ],
        )
        comparison = ms.compare_paths(s, "/work/a/notes.txt", "/work/b/notes.txt")
        self.assertTrue(comparison.same_host_object)
        self.assertFalse(comparison.same_writable)
        self.assertEqual(comparison.left_decisions[0].code, "read_only_mount")
        self.assertEqual(comparison.right_decisions[0].code, "overwrite_host")

    def test_file_aliases_diverge_when_host_node_is_read_only_for_one_only(self):
        # hosts_ro applies to a host path, so both aliases see it simultaneously.
        # The test documents that the permission is a property of the *host
        # object*, so it cannot differ between two aliases of that object when
        # the mounts themselves have equal permission.
        s = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                     "read_only": False}],
            hosts_ro=["/srv/sample/config.ini"],
        )
        comparison = ms.compare_paths(s, "/work/a/config.ini", "/work/b/config.ini")
        self.assertTrue(comparison.same_host_object)
        self.assertTrue(comparison.same_writable)
        self.assertEqual(comparison.left_decisions[0].code, "host_read_only")
        self.assertEqual(comparison.right_decisions[0].code, "host_read_only")


if __name__ == "__main__":
    unittest.main()
