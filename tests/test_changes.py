"""Before/after comparison: the writable range of each position changes."""

from __future__ import annotations

import unittest

from tests import helpers
import mountscope as ms


def sample_and_other():
    return helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER)


class ChangeReportTests(unittest.TestCase):
    def _before(self):
        return helpers.scenario(
            hosts=sample_and_other(),
            targets=["/work/a", "/work/b"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                 "read_only": False},
            ],
        )

    def _after(self):
        return helpers.scenario(
            hosts=sample_and_other(),
            targets=["/work/a", "/work/b"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "read_only": True, "priority": 1},
            ],
        )

    def test_both_positions_were_aliases_before(self):
        report = ms.compare_scenarios(self._before(), self._before())
        self.assertEqual(report.changed_paths(), ())

    def test_remount_changes_the_position_and_breaks_the_alias(self):
        report = ms.compare_scenarios(self._before(), self._after())

        delta_a = [d for d in report.deltas if d.virtual_path == "/work/a"][0]
        delta_b = [d for d in report.deltas if d.virtual_path == "/work/b"][0]

        self.assertIn("source", delta_a.changed)
        self.assertIn("host_path", delta_a.changed)
        self.assertIn("root_read_only", delta_a.changed)
        self.assertEqual(delta_a.after.source, "/srv/other")
        self.assertEqual(delta_a.before.source, "/srv/sample")
        self.assertEqual(delta_b.changed, ())

    def test_alias_change_is_reported(self):
        report = ms.compare_scenarios(self._before(), self._after())
        changes = {(change["kind"], change["host_path"]) for change in report.alias_changes}
        self.assertEqual(changes, {("dissolved", "/srv/sample")})
        dissolved = report.alias_changes[0]
        self.assertEqual(
            sorted(dissolved["virtual_paths"]), ["/work/a", "/work/b"]
        )

    def test_alias_stays_when_the_object_is_unchanged(self):
        report = ms.compare_scenarios(self._before(), self._before())
        self.assertEqual(report.alias_changes, ())

    def test_a_new_target_is_reported_as_added(self):
        after = helpers.scenario(
            hosts=helpers.tree(helpers.SAMPLE),
            targets=["/work/a", "/work/c"],
            mounts=[{"source": "/srv/sample", "targets": ["/work/a", "/work/c"],
                     "read_only": False}],
        )
        report = ms.compare_scenarios(
            helpers.scenario(
                targets=["/work/a"],
                mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                         "read_only": False}],
            ),
            after,
        )
        added = [d for d in report.deltas if d.virtual_path == "/work/c"][0]
        self.assertEqual(added.changed, ("target_added",))
        self.assertIsNone(added.before)
        self.assertIsNotNone(added.after)

    def test_turning_a_mount_read_only_flips_host_writability(self):
        # A new file is always allowed (upper layer); an existing host file is
        # only writable on a read-write mount.
        before = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                     "read_only": False}],
            targets=["/work/a/notes.txt"],
        )
        after = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                     "read_only": True}],
            targets=["/work/a/notes.txt"],
        )
        report = ms.compare_scenarios(before, after)
        delta = report.deltas[0]
        self.assertIn("writable", delta.changed)
        self.assertIn("write_code", delta.changed)
        self.assertEqual(delta.before_decisions[0].code, "overwrite_host")
        self.assertEqual(delta.after_decisions[0].code, "read_only_mount")

    def test_creating_a_new_file_stays_allowed_after_a_read_only_change(self):
        before = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                     "read_only": False}],
            targets=["/work/a/new.txt"],
        )
        after = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                     "read_only": True}],
            targets=["/work/a/new.txt"],
        )
        report = ms.compare_scenarios(before, after)
        delta = report.deltas[0]
        # Only the mount's declared read-only flag changed; the upper-layer
        # creation verdict did not.
        self.assertNotIn("writable", delta.changed)
        self.assertNotIn("write_code", delta.changed)
        self.assertEqual(delta.after_decisions[0].code, "create_in_upper")

    def test_masking_a_subdirectory_is_reported(self):
        before = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                     "read_only": False}]
        )
        after = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a"],
                     "read_only": False}],
            occluders=["/srv/sample/private"],
            targets=["/work/a/private"],
        )
        report = ms.compare_scenarios(before, after)
        delta = [d for d in report.deltas if d.virtual_path == "/work/a/private"][0]
        self.assertEqual(delta.changed, ("target_added",))
        self.assertEqual(delta.after.masked_by, "/work/a/private")

    def test_change_report_serialises(self):
        import json
        report = ms.compare_scenarios(self._before(), self._after())
        json.dumps(report.to_dict())

    def test_compare_is_deterministic(self):
        first = ms.compare_scenarios(self._before(), self._after()).to_dict()
        second = ms.compare_scenarios(self._before(), self._after()).to_dict()
        self.assertEqual(first, second)


class PurposedAliasTests(unittest.TestCase):
    """The scenario from the task: one sample, two positions, different purpose.

    /work/b is a plain read-only view of the sample.  /work/a is remounted over
    a different source, so its permission and content diverge from /work/b --
    the operators' question is whether that divergence is what they expect.
    """

    def test_two_aliases_get_different_permissions_after_remount(self):
        hosts = sample_and_other()
        before = helpers.scenario(
            hosts=hosts,
            targets=["/work/a/notes.txt", "/work/b/notes.txt"],
            mounts=[{"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                     "read_only": False}],
            comparators=[["/work/a/notes.txt", "/work/b/notes.txt"]],
        )
        after = helpers.scenario(
            hosts=hosts,
            targets=["/work/a/notes.txt", "/work/b/notes.txt"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/b"],
                 "read_only": True, "priority": 0},
                {"source": "/srv/other", "targets": ["/work/a"],
                 "read_only": False, "priority": 1},
            ],
            comparators=[["/work/a/notes.txt", "/work/b/notes.txt"]],
        )

        before_cmp = ms.analyse(before).comparisons[0]
        after_cmp = ms.analyse(after).comparisons[0]

        self.assertTrue(before_cmp.same_host_object)
        self.assertTrue(before_cmp.same_writable)
        self.assertFalse(after_cmp.same_host_object)
        self.assertFalse(after_cmp.same_writable)

        self.assertEqual(before_cmp.left_decisions[0].code, "overwrite_host")
        self.assertEqual(after_cmp.left_decisions[0].code, "overwrite_host")
        self.assertEqual(after_cmp.right_decisions[0].code, "read_only_mount")

        report = ms.compare_scenarios(before, after)
        self.assertEqual(
            set(report.changed_paths()),
            {"/work/a/notes.txt", "/work/b/notes.txt"},
        )


if __name__ == "__main__":
    unittest.main()
