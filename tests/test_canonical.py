import json
import unittest

from bootstrap_verifier import (
    JsonStripMetadataNormalizer,
    ReleasePolicy,
    strip_json_metadata,
)
from bootstrap_verifier.errors import CanonicalizationError


class CanonicalizerTests(unittest.TestCase):
    def test_strips_top_level_metadata_and_canonicalizes_formatting(self):
        raw = json.dumps(
            {
                "generated_at": "2026-12-03T00:00:00Z",
                "artifact": "pkg",
                "body": "same",
                "extra": {"z": 1, "a": 2},
            },
            indent=2,
        ).encode("utf-8")

        public = strip_json_metadata(["generated_at"])(raw)
        decoded = json.loads(public)

        self.assertNotIn("generated_at", decoded)
        self.assertEqual(
            public,
            json.dumps(
                {"artifact": "pkg", "body": "same", "extra": {"a": 2, "z": 1}},
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8"),
        )

    def test_strips_nested_metadata_paths(self):
        raw = json.dumps(
            {"payload": "x", "release": {"generated_at": "t", "version": "1"}},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        normalizer = JsonStripMetadataNormalizer(["release.generated_at"])
        public = normalizer(raw)
        self.assertEqual(json.loads(public), {"payload": "x", "release": {"version": "1"}})

    def test_missing_metadata_fields_are_ignored(self):
        raw = b'{"payload":"ok"}'
        self.assertEqual(strip_json_metadata(["absent"])(raw), b'{"payload":"ok"}')

    def test_invalid_json_raises_typed_error(self):
        with self.assertRaises(CanonicalizationError):
            strip_json_metadata(["generated_at"])(b"not json")

    def test_policy_projects_only_selected_targets(self):
        policy = ReleasePolicy(
            target_artifacts=["public_pkg"],
            normalizers={"public_pkg": strip_json_metadata(["generated_at"])},
        )
        snapshot = {
            "public_pkg": json.dumps({"generated_at": "t", "v": 1}).encode(),
            "raw_secret": b"keep-me",
        }
        projected = policy.public_snapshot(snapshot)
        self.assertEqual(set(projected), {"public_pkg"})
        self.assertEqual(projected["public_pkg"], b'{"v":1}')


if __name__ == "__main__":
    unittest.main()
