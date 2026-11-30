"""Tests for the declarative scenario loader and an end-to-end replay."""

import json
import os
import unittest

from labelreplay.engine import replay
from labelreplay.errors import ReplayError
from labelreplay.scenario import load_scenario

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLE = os.path.join(HERE, "..", "examples", "swap_scenario.json")


SCENARIO = {
    "labels": ["public", "internal", "confidential", "secret"],
    "root": {"id": "root", "policy": "default", "label": "internal"},
    "dirs": [
        {"id": "vault", "name": "vault", "parent": "root", "policy": "inherit", "label": "secret"},
        {"id": "pub", "name": "pub", "parent": "root", "policy": "default", "label": "public"},
    ],
    "files": [
        {"id": "f1", "name": "a.txt", "parent": "vault", "label": "public"},
        {"id": "f2", "name": "b.txt", "parent": "vault"},
    ],
    "authorizations": [
        {"id": "a1", "target_kind": "file", "target": "f1", "min_label": "public",
         "effective_from": 0, "revoked_at": 5},
    ],
    "commits": [
        {"id": "c1", "time": 1, "message": "release f1",
         "moves": [{"from": "/vault/a.txt", "to": "/pub/a.txt"}]},
        {"id": "c2", "time": 10, "message": "release f2 after revocation",
         "moves": [{"from": "/vault/b.txt", "to": "/pub/b.txt"}]},
    ],
}


class LoaderTests(unittest.TestCase):
    def test_load_and_replay(self):
        space, layout, commits, auths = load_scenario(SCENARIO)
        self.assertEqual(list(space.names), SCENARIO["labels"])
        self.assertEqual(layout.abs_name("vault"), "/vault")
        self.assertEqual(len(commits), 2)
        self.assertEqual(len(auths), 1)

        result = replay(layout, space, commits, auths)
        self.assertEqual(result.label_at("f1", 0), "secret")
        self.assertEqual(result.label_at("f1", 1), "public")
        self.assertEqual(result.audit_at(1).violations, ())
        self.assertEqual([f.file_id for f in result.audit_at(10).violations], ["f2"])

    def test_missing_required_key(self):
        broken = dict(SCENARIO)
        del broken["labels"]
        with self.assertRaises(ReplayError):
            load_scenario(broken)

    def test_unknown_policy_in_document(self):
        broken = json.loads(json.dumps(SCENARIO))
        broken["dirs"][0]["policy"] = "sometimes"
        with self.assertRaises(ReplayError):
            load_scenario(broken)

    def test_example_file_matches_inline_scenario(self):
        self.assertTrue(os.path.exists(EXAMPLE), f"missing example {EXAMPLE}")
        with open(EXAMPLE, encoding="utf-8") as fh:
            on_disk = json.load(fh)
        self.assertEqual(on_disk, SCENARIO)

    def test_as_dict_roundtrips(self):
        space, layout, commits, auths = load_scenario(SCENARIO)
        result = replay(layout, space, commits, auths)
        payload = result.as_dict()
        self.assertEqual(payload["labels"], SCENARIO["labels"])
        self.assertEqual(payload["final_labels"]["f1"], "public")
        self.assertEqual(payload["violations"],
                         [{"commit": "c2", "file_id": "f2", "old_label": "secret", "new_label": "public"}])


if __name__ == "__main__":
    unittest.main()
