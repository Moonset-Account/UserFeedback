"""Inspection and write decisions: object, layer, reason, upper vs host."""

from __future__ import annotations

import unittest

from tests import helpers
import mountscope as ms


def rw_scenario(**overrides):
    data = dict(
        mounts=[{"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                 "read_only": False}]
    )
    data.update(overrides)
    return helpers.scenario(**data)


class EffectiveObjectTests(unittest.TestCase):
    def test_file_is_resolved_from_the_host_source(self):
        s = helpers.scenario()
        inspection = ms.inspect_path(s, "/work/a/notes.txt")
        self.assertTrue(inspection.found)
        self.assertEqual(inspection.kind, "file")
        self.assertEqual(inspection.layer, "host")
        self.assertEqual(inspection.host_path, "/srv/sample/notes.txt")
        self.assertEqual(inspection.source, "/srv/sample")
        self.assertEqual(inspection.root, "/work/a")

    def test_directory_with_descendants_is_found(self):
        s = helpers.scenario()
        inspection = ms.inspect_path(s, "/work/a/logs")
        self.assertTrue(inspection.found)
        self.assertEqual(inspection.kind, "dir")
        self.assertEqual(inspection.host_path, "/srv/sample/logs")

    def test_implicit_directory_is_flagged(self):
        s = rw_scenario(hosts=[
            {"path": "/srv/sample", "kind": "dir"},
            {"path": "/srv/sample/deep/deeper/file.txt", "kind": "file"},
        ])
        implicit = ms.inspect_path(s, "/work/a/deep")
        explicit = ms.inspect_path(s, "/work/a")
        self.assertTrue(implicit.implicit_dir)
        self.assertFalse(explicit.implicit_dir)

    def test_missing_object_is_reported(self):
        s = helpers.scenario()
        inspection = ms.inspect_path(s, "/work/a/absent.txt")
        self.assertFalse(inspection.found)
        self.assertEqual(inspection.kind, "missing")
        self.assertEqual(inspection.layer, "none")

    def test_upper_file_shadows_the_host_file(self):
        s = rw_scenario(upper=[{"path": "/work/a/notes.txt", "content": "local"}])
        inspection = ms.inspect_path(s, "/work/a/notes.txt")
        self.assertEqual(inspection.layer, "upper")
        self.assertTrue(inspection.exists_in_host)
        self.assertTrue(inspection.exists_in_upper)

    def test_upper_file_creates_a_new_virtual_file(self):
        s = rw_scenario(upper=[{"path": "/work/a/created.txt", "content": "x"}])
        inspection = ms.inspect_path(s, "/work/a/created.txt")
        self.assertEqual(inspection.kind, "file")
        self.assertEqual(inspection.layer, "upper")
        self.assertFalse(inspection.exists_in_host)


class ReadOnlyMountTests(unittest.TestCase):
    def test_read_only_mount_still_accepts_new_files_in_the_upper_layer(self):
        # The task separates "new file in the temporary upper layer" from
        # "rewrite an existing host file".  A read-only sample directory blocks
        # only the second, because the first never touches a host node.
        s = helpers.scenario()  # read_only=True by default
        inspection = ms.inspect_path(s, "/work/a/new.txt")
        self.assertTrue(inspection.writable)
        self.assertEqual(inspection.write_code, "create_in_upper")
        decision = ms.decide_write(s, "/work/a/new.txt")
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.writes_to, "upper")

    def test_read_only_mount_refuses_host_rewrite(self):
        s = helpers.scenario()
        inspection = ms.inspect_path(s, "/work/a/notes.txt")
        self.assertFalse(inspection.writable)
        self.assertEqual(inspection.write_code, "read_only_mount")

    def test_read_only_mount_is_reported_on_the_inspection(self):
        s = helpers.scenario()
        self.assertTrue(ms.inspect_path(s, "/work/a/notes.txt").root_read_only)


class NewFileTests(unittest.TestCase):
    def test_new_file_is_created_in_the_upper_layer(self):
        s = rw_scenario()
        decision = ms.decide_write(s, "/work/a/new.txt", ms.MODE_CREATE)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.code, "create_in_upper")
        self.assertEqual(decision.writes_to, "upper")
        self.assertEqual(decision.target, "upper:/work/a/new.txt")
        self.assertFalse(decision.changes_host)

    def test_new_file_in_an_existing_subdirectory(self):
        s = rw_scenario()
        decision = ms.decide_write(s, "/work/a/logs/fresh.log")
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.code, "create_in_upper")

    def test_new_file_below_a_missing_directory_is_refused(self):
        s = rw_scenario()
        decision = ms.decide_write(s, "/work/a/no-such-dir/file.txt")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "parent_missing")

    def test_new_file_below_a_host_file_is_refused(self):
        s = rw_scenario()
        decision = ms.decide_write(s, "/work/a/notes.txt/child")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "parent_not_directory")


class HostRewriteTests(unittest.TestCase):
    def test_read_write_mount_allows_host_rewrite(self):
        s = rw_scenario()
        decision = ms.decide_write(s, "/work/a/notes.txt", ms.MODE_OVERWRITE)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.code, "overwrite_host")
        self.assertEqual(decision.writes_to, "host")
        self.assertEqual(decision.target, "host:/srv/sample/notes.txt")
        self.assertTrue(decision.changes_host)

    def test_hosts_ro_blocks_the_rewrite_even_on_a_read_write_mount(self):
        s = rw_scenario(hosts_ro=["/srv/sample/notes.txt"])
        inspection = ms.inspect_path(s, "/work/a/notes.txt")
        self.assertFalse(inspection.writable)
        self.assertTrue(inspection.host_read_only)
        self.assertEqual(inspection.write_code, "host_read_only")
        decision = ms.decide_write(s, "/work/a/notes.txt")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "host_read_only")

    def test_hosts_ro_does_not_block_a_sibling_file(self):
        s = rw_scenario(hosts_ro=["/srv/sample/notes.txt"])
        self.assertTrue(ms.inspect_path(s, "/work/a/config.ini").writable)

    def test_upper_file_is_rewritten_in_the_upper_layer(self):
        s = rw_scenario(upper=[{"path": "/work/a/notes.txt", "content": "local"}])
        decision = ms.decide_write(s, "/work/a/notes.txt", ms.MODE_OVERWRITE)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.code, "overwrite_upper")
        self.assertEqual(decision.target, "upper:/work/a/notes.txt")
        self.assertFalse(decision.changes_host)


class CreationVersusOverwriteTests(unittest.TestCase):
    def test_create_on_an_existing_path_is_refused(self):
        s = rw_scenario()
        decision = ms.decide_write(s, "/work/a/notes.txt", ms.MODE_CREATE)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "already_exists")

    def test_overwrite_on_a_missing_path_is_refused(self):
        s = rw_scenario()
        decision = ms.decide_write(s, "/work/a/absent.txt", ms.MODE_OVERWRITE)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "nothing_to_overwrite")

    def test_auto_infers_the_right_question(self):
        s = rw_scenario()
        self.assertEqual(
            ms.decide_write(s, "/work/a/notes.txt").code, "overwrite_host"
        )
        self.assertEqual(
            ms.decide_write(s, "/work/a/new.txt").code, "create_in_upper"
        )

    def test_decide_modes_returns_one_decision_per_mode(self):
        s = rw_scenario()
        decisions = ms.decide_modes(s, "/work/a/notes.txt")
        self.assertEqual(len(decisions), 3)
        self.assertEqual([d.mode for d in decisions], ["auto", "create", "overwrite"])
        self.assertEqual([d.allowed for d in decisions], [True, False, True])

    def test_unknown_mode_raises(self):
        s = rw_scenario()
        with self.assertRaises(ms.InputError):
            ms.decide_write(s, "/work/a/notes.txt", "append")

    def test_directory_is_not_writable(self):
        s = rw_scenario()
        decision = ms.decide_write(s, "/work/a/logs")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "directory")

    def test_path_outside_every_mount_is_refused(self):
        s = rw_scenario()
        decision = ms.decide_write(s, "/elsewhere/file.txt")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "no_mount")


class MaskedWritesTests(unittest.TestCase):
    def test_masked_path_is_not_writable(self):
        s = helpers.scenario(occluders=["/srv/sample/private"])
        decision = ms.decide_write(s, "/work/a/private/new.txt")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "masked")

    def test_masked_directory_itself_is_not_writable(self):
        s = helpers.scenario(occluders=["/srv/sample/private"])
        decision = ms.decide_write(s, "/work/a/private")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "masked")


class ReportTests(unittest.TestCase):
    def test_analyse_reports_every_target(self):
        s = helpers.scenario()
        report = ms.analyse(s)
        self.assertEqual(
            [item.virtual_path for item in report.targets], ["/work/a", "/work/b"]
        )
        self.assertEqual(set(report.decisions), {"/work/a", "/work/b"})
        self.assertEqual(report.warnings, ())

    def test_report_serialises_to_json(self):
        import json
        report = ms.analyse(helpers.scenario())
        json.dumps(report.to_dict())

    def test_inactive_mounts_become_warnings(self):
        s = helpers.scenario(
            targets=["/work/a", "/work/a/sub"],
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a/sub"]},
                {"source": "/srv/sample", "targets": ["/work/a"]},
            ],
        )
        report = ms.analyse(s)
        self.assertTrue(any("covered" in warning for warning in report.warnings))


if __name__ == "__main__":
    unittest.main()
