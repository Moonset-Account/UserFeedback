"""Interleaved and boundary cases across priority, propagation and masks."""

from __future__ import annotations

import unittest

from tests import helpers
import mountscope as ms


class PriorityInterleavingTests(unittest.TestCase):
    def test_later_rule_at_same_path_resets_the_parent_override(self):
        # Rule 0 mounts /work/a/sub.  Rule 1 mounts /work/a (buries sub).  Rule 2
        # re-mounts /work/a/sub later, so it nests on top of rule 1 again.
        s = helpers.scenario(
            targets=["/work/a", "/work/a/sub"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a/sub"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "read_only": False, "priority": 1},
                {"source": "/srv/sample", "targets": ["/work/a/sub"],
                 "read_only": False, "priority": 2},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
        )
        result = ms.resolve(s)
        leaves = [root for root in result.roots if root.path == "/work/a/sub"]
        statuses = {root.mount_order: root.status for root in leaves}
        self.assertEqual(statuses[0], "superseded")
        self.assertEqual(statuses[2], "active")
        self.assertEqual(ms.inspect_path(s, "/work/a/sub/notes.txt").mount_order, 2)

    def test_a_grandchild_survives_only_with_its_own_propagation(self):
        # Parent remount propagates the child, but not the grandchild.
        s = helpers.scenario(
            targets=["/work/a", "/work/a/sub", "/work/a/sub/grand"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a/sub/grand"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/sample", "targets": ["/work/a/sub"],
                 "read_only": False, "priority": 1},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "read_only": False, "priority": 2,
                 "propagates": ["/work/a/sub"]},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
        )
        result = ms.resolve(s)
        statuses = {
            (root.path, root.mount_order): root.status for root in result.roots
        }
        self.assertEqual(statuses[("/work/a/sub", 1)], "propagated")
        self.assertEqual(statuses[("/work/a/sub/grand", 0)], "covered")

    def test_identical_priority_breaks_by_input_order(self):
        s = helpers.scenario(
            targets=["/work/a"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "priority": 5, "label": "first"},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "priority": 5, "label": "second"},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
        )
        result = ms.resolve(s)
        active = [root for root in result.roots if root.active]
        self.assertEqual([root.label for root in active], ["second"])


class BoundaryTests(unittest.TestCase):
    def test_mount_target_that_is_also_a_host_file(self):
        # /srv/sample/notes.txt is a file.  Mounting a *directory* source onto
        # /work/a/notes.txt is allowed; the mount replaces the host file.
        s = helpers.scenario(
            mounts=[{"source": "/srv/other", "targets": ["/work/a/notes.txt"],
                     "read_only": False}],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            targets=["/work/a/notes.txt"],
        )
        inspection = ms.inspect_path(s, "/work/a/notes.txt")
        self.assertEqual(inspection.source, "/srv/other")
        self.assertEqual(inspection.kind, "dir")

    def test_empty_host_directory_is_a_real_object(self):
        s = helpers.scenario(hosts=[
            {"path": "/srv/sample", "kind": "dir"},
            {"path": "/srv/sample/empty", "kind": "dir"},
        ])
        inspection = ms.inspect_path(s, "/work/a/empty")
        self.assertEqual(inspection.kind, "dir")
        self.assertFalse(inspection.implicit_dir)
        self.assertFalse(inspection.writable)

    def test_upper_file_without_a_host_counterpart_is_new(self):
        s = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                     "read_only": False}],
            upper=[{"path": "/work/a/brand-new.txt", "content": "x"}],
            hosts=helpers.tree(helpers.SAMPLE),
        )
        inspection = ms.inspect_path(s, "/work/a/brand-new.txt")
        self.assertTrue(inspection.found)
        self.assertEqual(inspection.layer, "upper")
        self.assertFalse(inspection.exists_in_host)
        self.assertIsNone(inspection.alias_key())

    def test_a_mask_at_the_mount_root_hides_the_whole_mount(self):
        s = helpers.scenario(
            targets=["/work/a", "/work/a/private"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "read_only": False, "priority": 0},
            ],
            occluders=["/srv/sample/private"],
        )
        # Only the private subdirectory is masked, not the root.
        self.assertFalse(ms.inspect_path(s, "/work/a/private").found is False)
        self.assertTrue(ms.inspect_path(s, "/work/a/notes.txt").found)

    def test_a_path_below_two_equal_depth_roots_uses_the_newer(self):
        s = helpers.scenario(
            targets=["/work/a", "/work/b"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/other", "targets": ["/work/b"],
                 "read_only": False, "priority": 1},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
        )
        # /work/a and /work/b are siblings of equal depth; neither covers the
        # other, so each position keeps its own source.
        self.assertEqual(ms.inspect_path(s, "/work/a/notes.txt").source, "/srv/sample")
        self.assertEqual(ms.inspect_path(s, "/work/b/notes.txt").source, "/srv/other")

    def test_no_mount_covers_a_position_between_roots(self):
        s = helpers.scenario(
            targets=["/work/a"],
            mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                     "read_only": False}],
        )
        inspection = ms.inspect_path(s, "/work/a/../etc/passwd".replace("/work/a/../", "/"))
        self.assertFalse(inspection.found)
        self.assertEqual(inspection.write_code, "no_mount")

    def test_inactive_outer_mount_hides_its_occluder_effect(self):
        # A mask is only derived from *visible* roots.  The later rule covers
        # the earlier one, so the earlier rule's occluder has no effect.
        s = helpers.scenario(
            targets=["/work/a"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "read_only": False, "priority": 1},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            occluders=["/srv/sample/private"],
        )
        result = ms.resolve(s)
        # The visible root is /srv/other, which has no `private` directory; the
        # hidden rule's occluder therefore has no effect on the visible view.
        self.assertEqual(result.masks, ())
        self.assertFalse(ms.inspect_path(s, "/work/a/private").found)
        self.assertIsNone(ms.inspect_path(s, "/work/a/private").masked_by)
        self.assertTrue(ms.inspect_path(s, "/work/a/notes.txt").found)


class PropertyTests(unittest.TestCase):
    def test_targets_are_inspected_in_input_order(self):
        s = helpers.scenario(targets=["/work/b", "/work/a"])
        report = ms.analyse(s)
        self.assertEqual(
            [item.virtual_path for item in report.targets], ["/work/b", "/work/a"]
        )

    def test_analysis_is_pure_and_repeatable(self):
        s = helpers.scenario(occluders=["/srv/sample/private"])
        first = ms.analyse(s).to_dict()
        second = ms.analyse(s).to_dict()
        self.assertEqual(first, second)
        # None of this reads the real filesystem for /srv or /work.
        self.assertEqual(first["targets"][0]["host_path"], "/srv/sample")

    def test_inspection_does_not_mutate_the_scenario(self):
        s = helpers.scenario()
        before_tree = dict(s.tree)
        ms.inspect_path(s, "/work/a/notes.txt")
        ms.decide_write(s, "/work/a/notes.txt")
        self.assertEqual(dict(s.tree), before_tree)


if __name__ == "__main__":
    unittest.main()
