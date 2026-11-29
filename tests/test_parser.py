"""Parsing and input validation."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from tests import helpers
import mountscope as ms


class PathValidationTests(unittest.TestCase):
    def test_normalised_path_is_accepted(self):
        self.assertEqual(ms.normalize_path("/a/b"), "/a/b")
        self.assertEqual(ms.normalize_path("/"), "/")

    def test_root_can_be_refused(self):
        with self.assertRaises(ms.InputError):
            ms.normalize_path("/", allow_root=False)

    def test_rejects_relative_path(self):
        with self.assertRaises(ms.InputError):
            ms.normalize_path("a/b")

    def test_rejects_trailing_slash(self):
        with self.assertRaises(ms.InputError):
            ms.normalize_path("/a/b/")

    def test_rejects_dot_segments(self):
        for raw in ("/a/./b", "/a/../b"):
            with self.assertRaises(ms.InputError):
                ms.normalize_path(raw)

    def test_rejects_double_slash_and_backslash(self):
        for raw in ("/a//b", "/a\\b"):
            with self.assertRaises(ms.InputError):
                ms.normalize_path(raw)

    def test_rejects_nul_and_non_string(self):
        for raw in ("/a\x00b", 42, None):
            with self.assertRaises(ms.InputError):
                ms.normalize_path(raw)


class HostTreeValidationTests(unittest.TestCase):
    def test_file_cannot_have_descendants(self):
        with self.assertRaises(ms.InputError):
            ms.parse_scenario(
                {
                    "targets": ["/w"],
                    "hosts": [
                        {"path": "/s", "kind": "dir"},
                        {"path": "/s/file", "kind": "file"},
                        {"path": "/s/file/child", "kind": "file"},
                    ],
                    "mounts": [{"source": "/s", "targets": ["/w"]}],
                }
            )

    def test_duplicate_host_path_is_rejected(self):
        with self.assertRaises(ms.InputError):
            ms.parse_scenario(
                {
                    "targets": ["/w"],
                    "hosts": [
                        {"path": "/s", "kind": "dir"},
                        {"path": "/s", "kind": "dir"},
                    ],
                    "mounts": [{"source": "/s", "targets": ["/w"]}],
                }
            )

    def test_unknown_kind_is_rejected(self):
        with self.assertRaises(ms.InputError):
            ms.parse_scenario(
                {
                    "targets": ["/w"],
                    "hosts": [{"path": "/s", "kind": "socket"}],
                    "mounts": [{"source": "/s", "targets": ["/w"]}],
                }
            )


class MountValidationTests(unittest.TestCase):
    def test_missing_source_is_rejected(self):
        with self.assertRaises(ms.InputError):
            ms.parse_scenario(
                {
                    "targets": ["/w"],
                    "hosts": [{"path": "/s", "kind": "dir"}],
                    "mounts": [{"source": "/nope", "targets": ["/w"]}],
                }
            )

    def test_file_source_is_rejected(self):
        with self.assertRaises(ms.InputError):
            ms.parse_scenario(
                {
                    "targets": ["/w"],
                    "hosts": [
                        {"path": "/s", "kind": "dir"},
                        {"path": "/s/f", "kind": "file"},
                    ],
                    "mounts": [{"source": "/s/f", "targets": ["/w"]}],
                }
            )

    def test_root_target_is_rejected(self):
        with self.assertRaises(ms.InputError):
            ms.parse_scenario(
                {
                    "targets": ["/w"],
                    "hosts": [{"path": "/s", "kind": "dir"}],
                    "mounts": [{"source": "/s", "targets": ["/"]}],
                }
            )

    def test_overlapping_targets_in_one_rule_are_rejected(self):
        with self.assertRaises(ms.InputError):
            ms.parse_scenario(
                {
                    "targets": ["/w"],
                    "hosts": [{"path": "/s", "kind": "dir"}],
                    "mounts": [{"source": "/s", "targets": ["/w", "/w/sub"]}],
                }
            )

    def test_propagation_of_own_target_is_rejected(self):
        with self.assertRaises(ms.InputError):
            ms.parse_scenario(
                {
                    "targets": ["/w"],
                    "hosts": [{"path": "/s", "kind": "dir"}],
                    "mounts": [
                        {"source": "/s", "targets": ["/w"], "propagates": ["/w"]}
                    ],
                }
            )

    def test_propagation_must_name_another_mount_target(self):
        with self.assertRaises(ms.InputError):
            ms.parse_scenario(
                {
                    "targets": ["/w", "/w/sub"],
                    "hosts": [{"path": "/s", "kind": "dir"}],
                    "mounts": [
                        {"source": "/s", "targets": ["/w/sub"]},
                        {"source": "/s", "targets": ["/w"], "propagates": ["/w/x"]},
                    ],
                }
            )

    def test_unknown_mount_key_is_rejected(self):
        with self.assertRaises(ms.InputError):
            ms.parse_scenario(
                {
                    "targets": ["/w"],
                    "hosts": [{"path": "/s", "kind": "dir"}],
                    "mounts": [{"source": "/s", "targets": ["/w"], "mode": "rw"}],
                }
            )


class HostsRoAndOccluderValidationTests(unittest.TestCase):
    def test_hosts_ro_must_exist(self):
        with self.assertRaises(ms.InputError):
            helpers.scenario(hosts_ro=["/srv/sample/missing.txt"])

    def test_occluder_must_be_directory(self):
        with self.assertRaises(ms.InputError):
            helpers.scenario(occluders=["/srv/sample/notes.txt"])

    def test_occluder_must_be_empty(self):
        with self.assertRaises(ms.InputError):
            helpers.scenario(occluders=["/srv/sample/logs"])

    def test_occluder_must_be_below_a_source(self):
        with self.assertRaises(ms.InputError):
            helpers.scenario(occluders=["/srv/unrelated"])


class UpperValidationTests(unittest.TestCase):
    def test_upper_file_cannot_replace_host_directory(self):
        with self.assertRaises(ms.InputError):
            helpers.scenario(upper=[{"path": "/work/a/logs"}])

    def test_upper_file_hidden_by_occluder_is_accepted_but_unreachable(self):
        s = helpers.scenario(
            occluders=["/srv/sample/private"],
            upper=[{"path": "/work/a/private/x.txt"}],
        )
        inspection = ms.inspect_path(s, "/work/a/private/x.txt")
        self.assertEqual(inspection.layer, "mask")
        self.assertFalse(inspection.found)

    def test_upper_cannot_contain_two_paths_in_conflict(self):
        with self.assertRaises(ms.InputError):
            helpers.scenario(
                upper=[{"path": "/work/a/x"}, {"path": "/work/a/x/y"}]
            )


class ComparatorValidationTests(unittest.TestCase):
    def test_comparator_must_be_a_target(self):
        with self.assertRaises(ms.InputError):
            helpers.scenario(comparators=[["/work/a", "/work/z"]])

    def test_comparator_cannot_compare_a_path_with_itself(self):
        with self.assertRaises(ms.InputError):
            helpers.scenario(comparators=[["/work/a", "/work/a"]])

    def test_comparator_pairs_are_parsed(self):
        s = helpers.scenario(comparators=[["/work/a", "/work/b"]])
        self.assertEqual(s.comparators, (("/work/a", "/work/b"),))


class LoaderTests(unittest.TestCase):
    def _write(self, payload, suffix=".json"):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=suffix, delete=False, encoding="utf-8"
        )
        handle.write(payload)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_load_valid_json(self):
        path = self._write(json.dumps({
            "targets": ["/work/a"],
            "hosts": [{"path": "/srv/sample", "kind": "dir"}],
            "mounts": [{"source": "/srv/sample", "targets": ["/work/a"]}],
        }))
        loaded = ms.load_scenario(path)
        self.assertEqual(loaded.targets, ("/work/a",))

    def test_invalid_json_raises_input_error(self):
        path = self._write("{not json")
        with self.assertRaises(ms.InputError):
            ms.load_scenario(path)

    def test_json_with_semantic_error_raises_input_error(self):
        path = self._write(json.dumps({"targets": ["w"]}))
        with self.assertRaises(ms.InputError):
            ms.load_scenario(path)

    def test_utf8_requirement(self):
        handle = tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False)
        handle.write(b'{"targets": ["/\xff"]}')
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        with self.assertRaises(ms.InputError):
            ms.load_scenario(handle.name)


if __name__ == "__main__":
    unittest.main()
