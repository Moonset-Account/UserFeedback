"""Mount resolution: priority, parent override, propagation, masks."""

from __future__ import annotations

import unittest

from tests import helpers
import mountscope as ms


def statuses(scenario):
    return {(root.path, root.mount_order): root.status for root in ms.resolve(scenario).roots}


class SamePathPriorityTests(unittest.TestCase):
    def test_later_rule_wins_at_an_identical_path(self):
        s = helpers.scenario(
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                 "read_only": False, "label": "first"},
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "read_only": True, "label": "second"},
            ]
        )
        result = ms.resolve(s)
        at_a = [root for root in result.roots if root.path == "/work/a"]
        self.assertEqual(len(at_a), 2)
        self.assertEqual([root.status for root in at_a], ["superseded", "active"])
        self.assertEqual(at_a[1].label, "second")

    def test_explicit_priority_beats_input_order(self):
        s = helpers.scenario(
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "read_only": False, "priority": 10, "label": "high"},
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "read_only": True, "priority": 0, "label": "low"},
            ]
        )
        result = ms.resolve(s)
        active = [root for root in result.roots if root.active]
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].label, "high")

    def test_superseded_rule_contributes_no_content(self):
        s = helpers.scenario(
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"], "read_only": False},
                {"source": "/srv/other", "targets": ["/work/a"], "read_only": False},
            ],
        )
        inspection = ms.inspect_path(s, "/work/a/notes.txt")
        self.assertEqual(inspection.host_path, "/srv/other/notes.txt")
        self.assertEqual(inspection.source, "/srv/other")


class ParentOverrideTests(unittest.TestCase):
    def _nested(self, propagates=None):
        mounts = [
            {"source": "/srv/sample", "targets": ["/work/a/sub"], "read_only": False},
        ]
        parent = {"source": "/srv/sample", "targets": ["/work/a"], "read_only": False}
        if propagates is not None:
            parent["propagates"] = propagates
        return helpers.scenario(targets=["/work/a", "/work/a/sub"], mounts=mounts + [parent])

    def test_newer_parent_buries_child_without_propagation(self):
        s = self._nested()
        result = ms.resolve(s)
        child = [root for root in result.roots if root.path == "/work/a/sub"][0]
        self.assertEqual(child.status, "covered")
        self.assertFalse(child.active)
        self.assertIn("does not propagate", child.reason)

    def test_explicit_propagation_keeps_child_visible(self):
        s = self._nested(propagates=["/work/a/sub"])
        result = ms.resolve(s)
        child = [root for root in result.roots if root.path == "/work/a/sub"][0]
        self.assertEqual(child.status, "propagated")
        self.assertTrue(child.active)

    def test_child_mounted_after_parent_nests_normally(self):
        s = helpers.scenario(
            targets=["/work/a", "/work/a/sub"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"], "read_only": False},
                {"source": "/srv/sample", "targets": ["/work/a/sub"], "read_only": True},
            ],
        )
        result = ms.resolve(s)
        child = [root for root in result.roots if root.path == "/work/a/sub"][0]
        self.assertEqual(child.status, "active")
        inspection = ms.inspect_path(s, "/work/a/sub/notes.txt")
        self.assertEqual(inspection.mount_order, 1)

    def test_deepest_root_governs_descendant_paths(self):
        s = helpers.scenario(
            targets=["/work/a", "/work/a/sub"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"], "read_only": False},
                {"source": "/srv/sample", "targets": ["/work/a/sub"], "read_only": True},
            ],
        )
        # /work/a/notes.txt is governed by root 0; /work/a/sub/notes.txt by root 1.
        self.assertEqual(ms.inspect_path(s, "/work/a/notes.txt").mount_order, 0)
        self.assertEqual(ms.inspect_path(s, "/work/a/sub/notes.txt").mount_order, 1)


class MaskTests(unittest.TestCase):
    def test_occluder_becomes_an_empty_directory_at_each_target(self):
        s = helpers.scenario(occluders=["/srv/sample/private"])
        result = ms.resolve(s)
        self.assertEqual(
            {mask.path for mask in result.masks},
            {"/work/a/private", "/work/b/private"},
        )

    def test_everything_below_a_mask_is_hidden(self):
        s = helpers.scenario(
            targets=["/work/a", "/work/a/private"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "read_only": False},
                {"source": "/srv/other", "targets": ["/work/a/private"],
                 "read_only": False},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            occluders=["/srv/sample/private"],
        )
        at = ms.inspect_path(s, "/work/a/private")
        below = ms.inspect_path(s, "/work/a/private/notes.txt")
        self.assertEqual(at.kind, "dir")
        self.assertEqual(at.masked_by, "/work/a/private")
        # The host occupants of /work/a/private are replaced by the empty dir.
        self.assertFalse(below.found)
        self.assertEqual(below.masked_by, "/work/a/private")

    def test_mask_hides_an_inner_mount(self):
        s = helpers.scenario(
            targets=["/work/a", "/work/a/private"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"], "read_only": False},
                {"source": "/srv/sample", "targets": ["/work/a/private"],
                 "read_only": False},
            ],
            occluders=["/srv/sample/private"],
        )
        result = ms.resolve(s)
        inner = [root for root in result.roots if root.path == "/work/a/private"][0]
        self.assertEqual(inner.status, "masked")
        self.assertFalse(inner.active)

    def test_mask_covers_the_upper_layer(self):
        s = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                     "read_only": False},
                    {"source": "/srv/other", "targets": ["/work/a/private"],
                     "read_only": False}],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            occluders=["/srv/sample/private"],
            upper=[{"path": "/work/a/private/notes.txt", "content": "x"}],
        )
        inspection = ms.inspect_path(s, "/work/a/private/notes.txt")
        self.assertEqual(inspection.layer, "mask")
        self.assertEqual(inspection.masked_by, "/work/a/private")
        self.assertFalse(inspection.found)


class ResolutionReportTests(unittest.TestCase):
    def test_inactive_roots_appear_in_issues(self):
        s = helpers.scenario(
            targets=["/work/a", "/work/a/sub"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a/sub"]},
                {"source": "/srv/sample", "targets": ["/work/a"]},
            ],
        )
        resolution = ms.resolve(s)
        self.assertEqual(len(resolution.issues), 1)
        self.assertEqual(resolution.issues[0]["status"], "covered")

    def test_to_dict_is_json_friendly(self):
        import json
        s = helpers.scenario()
        payload = ms.resolve(s).to_dict()
        json.dumps(payload)
        self.assertIn("roots", payload)


if __name__ == "__main__":
    unittest.main()
