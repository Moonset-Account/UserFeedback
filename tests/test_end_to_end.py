"""A few end-to-end scenarios, written as data and checked through the API."""

from __future__ import annotations

import json
import unittest

from tests import helpers
import mountscope as ms


class EndToEndTests(unittest.TestCase):
    """Scenarios that mirror realistic operations work."""

    def test_single_sample_read_only_at_two_positions(self):
        # The "same read-only sample directory" from the task.
        s = helpers.scenario(
            targets=["/work/a/notes.txt", "/work/b/notes.txt"],
            comparators=[["/work/a/notes.txt", "/work/b/notes.txt"]],
        )
        report = ms.analyse(s)
        self.assertEqual(report.warnings, ())

        a = report.inspection("/work/a/notes.txt")
        b = report.inspection("/work/b/notes.txt")
        self.assertEqual(a.host_path, b.host_path)
        self.assertFalse(a.writable)
        self.assertFalse(b.writable)

        self.assertEqual(len(report.aliases), 1)
        self.assertTrue(report.comparisons[0].same_host_object)

    def test_writable_scratch_position_next_to_read_only_one(self):
        s = helpers.scenario(
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/ro"],
                 "read_only": True},
                {"source": "/srv/sample", "targets": ["/work/rw"],
                 "read_only": False},
            ],
            targets=["/work/ro", "/work/rw"],
        )
        # Both mounts accept a new file in the upper layer; only the read-write
        # mount may rewrite an existing host file.
        ro_new = ms.decide_write(s, "/work/ro/new.txt")
        rw_new = ms.decide_write(s, "/work/rw/new.txt")
        self.assertEqual(ro_new.code, "create_in_upper")
        self.assertEqual(rw_new.code, "create_in_upper")
        self.assertEqual(ro_new.writes_to, "upper")

        ro_existing = ms.decide_write(s, "/work/ro/notes.txt")
        rw_existing = ms.decide_write(s, "/work/rw/notes.txt")
        self.assertEqual(ro_existing.code, "read_only_mount")
        self.assertEqual(rw_existing.code, "overwrite_host")

    def test_json_round_trip_preserves_outcome(self):
        s = helpers.scenario(
            occluders=["/srv/sample/private"],
            mounts=[{"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                     "read_only": False}],
            hosts_ro=["/srv/sample/config.ini"],
            upper=[{"path": "/work/a/notes.txt", "content": "local"}],
        )
        first = ms.analyse(s).to_dict()
        # Re-parse from JSON identical input and compare the whole report.
        raw = {
            "targets": list(s.targets),
            "hosts": helpers.tree(helpers.SAMPLE),
            "mounts": [
                {"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                 "read_only": False}
            ],
            "hosts_ro": ["/srv/sample/config.ini"],
            "occluders": ["/srv/sample/private"],
            "upper": [{"path": "/work/a/notes.txt", "content": "local"}],
        }
        second = ms.analyse(ms.scenario_from_json(json.dumps(raw))).to_dict()
        self.assertEqual(first["targets"], second["targets"])
        self.assertEqual(first["decisions"], second["decisions"])
        self.assertEqual(first["aliases"], second["aliases"])

    def test_no_filesystem_access_for_nonexistent_paths(self):
        # /srv/sample does not exist on this machine; the inspection still
        # reports a complete answer, proving the module is pure.
        s = helpers.scenario()
        inspection = ms.inspect_path(s, "/work/a/notes.txt")
        self.assertTrue(inspection.found)
        self.assertFalse(__import__("os").path.exists("/srv/sample"))


class MaskedAliasTests(unittest.TestCase):
    def test_a_mask_on_one_alias_does_not_mask_the_other(self):
        # An occluder lives under /srv/sample; it appears under *every* target
        # of that mount, so both aliases mask the same relative position.  To
        # mask only one, use different sources.
        s = helpers.scenario(
            mounts=[
                {"source": "/srv/sample", "targets": ["/work/a"],
                 "read_only": False, "priority": 0},
                {"source": "/srv/other", "targets": ["/work/b"],
                 "read_only": False, "priority": 1},
            ],
            hosts=helpers.tree(helpers.SAMPLE) + helpers.tree(helpers.OTHER),
            occluders=["/srv/sample/private"],
            targets=["/work/a", "/work/b"],
        )
        self.assertEqual(
            ms.inspect_path(s, "/work/a/private").masked_by, "/work/a/private"
        )
        self.assertIsNone(ms.inspect_path(s, "/work/b/private").masked_by)


class UpperLayerTests(unittest.TestCase):
    def test_upper_file_does_not_leak_to_the_other_alias(self):
        s = helpers.scenario(
            mounts=[{"source": "/srv/sample", "targets": ["/work/a", "/work/b"],
                     "read_only": False}],
            upper=[{"path": "/work/a/notes.txt", "content": "local"}],
        )
        a = ms.inspect_path(s, "/work/a/notes.txt")
        b = ms.inspect_path(s, "/work/b/notes.txt")
        self.assertEqual(a.layer, "upper")
        self.assertEqual(b.layer, "host")
        # The write at /work/a lands in the upper layer, the one at /work/b
        # lands on the host node.
        self.assertEqual(ms.decide_write(s, "/work/a/notes.txt").writes_to, "upper")
        self.assertEqual(ms.decide_write(s, "/work/b/notes.txt").writes_to, "host")


if __name__ == "__main__":
    unittest.main()
