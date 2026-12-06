"""Versioning: coexistence, immutability, tagged export records and reload."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_ROOT = _TESTS_DIR.parent
for _p in (str(_ROOT), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pseudonym_perm import (  # noqa: E402
    DEMO_KEY,
    DEMO_RESERVED,
    DEMO_VERSION,
    EXPORT_FORMAT,
    ExportFormatError,
    PseudonymLibrary,
    UnknownVersionError,
    VersionExistsError,
)


class VersionRegistryTests(unittest.TestCase):
    def test_versions_coexist_and_are_independent(self):
        lib = PseudonymLibrary()
        cfg1 = lib.add_version(
            "license-v1", 100, 109, DEMO_RESERVED, key=b"key-v1"
        )
        cfg2 = lib.add_version(
            "license-v2", 100, 109, reserved=(100, 102, 104, 108), key=b"key-v2"
        )
        self.assertEqual(lib.versions(), ("license-v1", "license-v2"))
        self.assertIs(lib.get_version("license-v1"), cfg1)
        self.assertIs(lib.get_version("license-v2"), cfg2)

        # Same real number gets different pseudonyms under the two versions
        # (different key and different reserved compression).
        p1 = lib.encode("license-v1", 101)
        p2 = lib.encode("license-v2", 101)
        self.assertNotEqual(p1, p2)
        self.assertEqual(lib.decode("license-v1", p1), 101)
        self.assertEqual(lib.decode("license-v2", p2), 101)

    def test_changing_config_under_same_id_is_rejected(self):
        lib = PseudonymLibrary()
        lib.add_version("v", 100, 109, (100,), key=b"k1")
        # Same id + same config is idempotent.
        again = lib.add_version("v", 100, 109, [100], key=b"k1")
        self.assertEqual(again.version, "v")
        # Rotating the key under the old id must fail.
        with self.assertRaises(VersionExistsError) as ctx:
            lib.add_version("v", 100, 109, (100,), key=b"k2")
        self.assertEqual(ctx.exception.version, "v")
        # Changing the reserved set under the old id must fail too.
        with self.assertRaises(VersionExistsError):
            lib.add_version("v", 100, 109, (100, 101), key=b"k1")
        # The original configuration still works unchanged.
        self.assertEqual(lib.encode("v", 101), lib.encode("v", 101))

    def test_unknown_version_raises(self):
        lib = PseudonymLibrary()
        for call in (
            lambda: lib.encode("nope", 1),
            lambda: lib.decode("nope", 1),
            lambda: lib.export_record("nope", 1),
        ):
            with self.assertRaises(UnknownVersionError):
                call()

    def test_empty_version_id_rejected(self):
        lib = PseudonymLibrary()
        with self.assertRaises(Exception):
            lib.add_version("", 1, 2, key=b"k")

    def test_old_exports_recover_with_original_version_after_new_version(self):
        lib = PseudonymLibrary()
        lib.add_version(DEMO_VERSION, 100, 109, DEMO_RESERVED, key=DEMO_KEY)
        old_records = [lib.export_record(DEMO_VERSION, n) for n in (101, 102, 103, 105, 106, 107, 109)]
        for record in old_records:
            self.assertEqual(record["format"], EXPORT_FORMAT)
            self.assertEqual(record["version"], DEMO_VERSION)

        # Business rotates reserved area + key -> brand-new version id.
        lib.add_version(
            "demo-small-v2", 100, 109, reserved=(100, 104, 108, 109),
            key=b"rotated-synthetic-key-2026",
        )
        self.assertEqual(len(lib.versions()), 2)

        # All old exports still decode via their original version.
        for record in old_records:
            self.assertEqual(lib.restore_record(record), record["original"])

        # New-version exports use the new configuration.
        new_record = lib.export_record("demo-small-v2", 101)
        self.assertEqual(lib.restore_record(new_record), 101)
        self.assertNotEqual(new_record["pseudonym"], old_records[0]["pseudonym"])

    def test_registry_dict_roundtrip_simulates_new_process(self):
        lib = PseudonymLibrary()
        lib.add_version(DEMO_VERSION, 100, 109, DEMO_RESERVED, key=DEMO_KEY)
        lib.add_version("v2", 0, 19, (0, 19), key=b"second-key")
        records = [lib.export_record(DEMO_VERSION, n) for n in (101, 109)]
        records += [lib.export_record("v2", n) for n in (1, 18)]

        restored = PseudonymLibrary.from_dict(lib.to_dict())
        self.assertEqual(restored.versions(), lib.versions())
        for record in records:
            self.assertEqual(restored.restore_record(record), record["original"])
        # Config contents (including key) survived.
        self.assertEqual(
            restored.get_version(DEMO_VERSION).key, DEMO_KEY
        )

    def test_save_load_json_file(self):
        lib = PseudonymLibrary()
        lib.add_version(DEMO_VERSION, 100, 109, DEMO_RESERVED, key=DEMO_KEY)
        record = lib.export_record(DEMO_VERSION, 107)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "versions.json"
            lib.save(path)
            self.assertTrue(path.exists())
            on_disk = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["format"], "pseudonym-perm-versions/1")
            loaded = PseudonymLibrary.load(path)
            self.assertEqual(loaded.restore_record(record), 107)
            # File permissions are tightened to owner-only where supported.
            mode = path.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)

    def test_record_format_validation(self):
        lib = PseudonymLibrary()
        lib.add_version(DEMO_VERSION, 100, 109, DEMO_RESERVED, key=DEMO_KEY)
        good = lib.export_record(DEMO_VERSION, 101)
        self.assertEqual(lib.restore_record(good), 101)

        bad_records = [
            None,
            {},
            {"format": "something-else", "version": DEMO_VERSION, "pseudonym": 102},
            {"format": EXPORT_FORMAT, "version": "", "pseudonym": 102},
            {"format": EXPORT_FORMAT, "version": DEMO_VERSION, "pseudonym": "102"},
            {"format": EXPORT_FORMAT, "version": "missing", "pseudonym": 102},
        ]
        for bad in bad_records:
            with self.subTest(bad=bad):
                with self.assertRaises((ExportFormatError, UnknownVersionError)):
                    lib.restore_record(bad)

    def test_from_dict_rejects_bad_file(self):
        with self.assertRaises(ExportFormatError):
            PseudonymLibrary.from_dict({"format": "wrong"})
        with self.assertRaises(ExportFormatError):
            PseudonymLibrary.from_dict(
                {"format": "pseudonym-perm-versions/1", "versions": [{"version": "x"}]}
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
