"""Statement-level acceptance checks, one per requirement in the task.

These mirror the manual walk-through: each test names a requirement and asserts
the smallest observable fact that proves it.  They intentionally overlap the
detailed suites but read as a checklist.
"""

from __future__ import annotations

import json
import os
import unittest

from tests import helpers
import mountscope as ms


class StatementAcceptanceTests(unittest.TestCase):
    """One test per clause of the task statement."""

    def test_same_sample_at_two_positions_is_one_alias(self):
        s = helpers.scenario(
            targets=["/work/a/notes.txt", "/work/b/notes.txt"],
            comparators=[["/work/a/notes.txt", "/work/b/notes.txt"]],
        )
        comparator = ms.analyse(s).comparisons[0]
        self.assertTrue(comparator.same_host_object)
        self.assertEqual(
            comparator.left_inspection.host_path, "/srv/sample/notes.txt"
        )

    def test_same_path_uses_input_priority(self):
        s = helpers.scenario(
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"], "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"], "priority": 9},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
        )
        self.assertEqual(
            ms.inspect_path(s, "/work/a/notes.txt").host_path,
            "/srv/other/notes.txt",
        )

    def test_covering_parent_buries_child_unless_propagated(self):
        buried = helpers.scenario(
            targets=["/work/a", "/work/a/sub"],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a/sub"],
                 "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"], "priority": 1},
            ],
        )
        self.assertEqual(
            ms.inspect_path(buried, "/work/a/sub/notes.txt").source,
            "/srv/other",
        )

        kept = helpers.scenario(
            targets=["/work/a", "/work/a/sub"],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a/sub"],
                 "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "priority": 1, "propagates": ["/work/a/sub"]},
            ],
        )
        self.assertEqual(
            ms.inspect_path(kept, "/work/a/sub/notes.txt").source,
            "/srv/sample",
        )

    def test_new_file_and_host_rewrite_are_judged_separately(self):
        s = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                     "read_only": True}],
            targets=["/work/a"],
        )
        new_file = ms.decide_write(s, "/work/a/new.txt")
        rewrite = ms.decide_write(s, "/work/a/notes.txt")
        self.assertTrue(new_file.allowed)
        self.assertEqual(new_file.writes_to, "upper")
        self.assertFalse(rewrite.allowed)
        self.assertEqual(rewrite.code, "read_only_mount")

    def test_empty_directory_occluder_masks_the_mount(self):
        s = helpers.scenario(
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "read_only": False},
                {"source": "/srv/other", "targets": ["/work/a/private"],
                 "read_only": False, "priority": 1},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            occluders=["/srv/sample/private"],
            targets=["/work/a/private"],
        )
        self.assertEqual(
            ms.inspect_path(s, "/work/a/private").masked_by, "/work/a/private"
        )
        self.assertEqual(ms.decide_write(s, "/work/a/private/x").code, "masked")

    def test_remount_breaks_the_alias_between_the_two_positions(self):
        before = helpers.scenario(
            targets=["/work/a/notes.txt", "/work/b/notes.txt"],
            mounts=[{"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                     "read_only": False}],
            comparators=[["/work/a/notes.txt", "/work/b/notes.txt"]],
        )
        after = helpers.scenario(
            targets=["/work/a/notes.txt", "/work/b/notes.txt"],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "read_only": True, "priority": 1},
            ],
            comparators=[["/work/a/notes.txt", "/work/b/notes.txt"]],
        )
        report = ms.compare_scenarios(before, after)
        self.assertEqual([c["kind"] for c in report.alias_changes], ["dissolved"])
        self.assertFalse(report.after.comparisons[0].same_host_object)
        self.assertEqual(list(report.changed_paths()), ["/work/a/notes.txt"])

    def test_no_real_filesystem_access_is_required(self):
        self.assertFalse(os.path.exists("/srv/sample"))
        s = helpers.scenario()
        self.assertTrue(ms.inspect_path(s, "/work/a/logs/app.log").found)

    def test_report_is_json_serialisable(self):
        report = ms.analyse(helpers.scenario())
        json.dumps(report.to_dict())


if __name__ == "__main__":
    unittest.main()
