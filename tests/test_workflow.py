"""End-to-end outsourcing-reconciliation workflow with synthetic data.

Simulates the real use case: the business hands out version-tagged pseudonyms
for a batch of license numbers; the outsourcing side returns pseudonyms plus
its own reconciliation payload; the business reverses them with the same
version.  Also exercises batch-level handling of reserved inputs and recovery
of old batches after a version rotation and a registry reload.
"""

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
    ReservedNumberError,
    PseudonymLibrary,
)

LO, HI = 200_000, 200_999
RESERVED_V1 = (200_000, 200_001, 200_500, 200_999)  # both low/high boundaries + interior
KEY_V1 = b"synthetic-outsource-key-v1-2026q4"
VERSION_V1 = "outsource-2026q4-v1"

RESERVED_V2 = (200_000, 200_001, 200_100, 200_500, 200_999)  # one more reserved
KEY_V2 = b"synthetic-outsource-key-v2-2027q1"
VERSION_V2 = "outsource-2027q1-v2"


class OutsourcingWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.lib = PseudonymLibrary()
        self.cfg1 = self.lib.add_version(
            VERSION_V1, LO, HI, RESERVED_V1, key=KEY_V1
        )

    def test_full_domain_batch_export_and_reconcile(self):
        domain = self.cfg1.domain
        self.assertEqual(domain.m, 996)  # 1000 range numbers - 4 reserved
        self.assertEqual(domain.width, 10)  # 2^10 = 1024 >= 996

        # Export the ENTIRE assignable domain as the outsourcing batch.
        batch = [self.lib.export_record(VERSION_V1, n) for n in domain.usable]
        self.assertEqual(len(batch), 996)

        # Every pseudonym is a legal, non-reserved number in the range and the
        # pseudonym batch has no duplicates (one-to-one).
        pseudonyms = [r["pseudonym"] for r in batch]
        self.assertEqual(len(set(pseudonyms)), 996)
        self.assertTrue(all(LO <= p <= HI for p in pseudonyms))
        self.assertTrue(set(pseudonyms).isdisjoint(RESERVED_V1))
        self.assertEqual(set(pseudonyms), set(domain.usable))

        # Simulate the outsourced party returning a payload keyed by pseudonym,
        # carrying the batch row index from the export order.
        returned = {
            record["pseudonym"]: f"reconcile-row-{i:04d}"
            for i, record in enumerate(batch)
        }

        # Business reconciles by reversing each returned pseudonym.
        reconciled = {}
        for pseudonym, payload in returned.items():
            original = self.lib.decode(VERSION_V1, pseudonym)
            reconciled[original] = payload
        for i, record in enumerate(batch):
            self.assertEqual(
                reconciled[record["original"]], f"reconcile-row-{i:04d}"
            )

    def test_reserved_input_in_batch_is_reported_not_corrupted(self):
        # A batch containing a reserved number: the library raises a precise
        # error; a batch driver can collect/reject that row without affecting
        # the rest of the batch.
        good_numbers = [200_002, 200_003, 200_499, 200_501, 200_998]
        results, errors = {}, {}
        for number in good_numbers + [200_000, 200_500]:
            try:
                results[number] = self.lib.encode(VERSION_V1, number)
            except ReservedNumberError as exc:
                errors[number] = str(exc)

        self.assertEqual(set(results), set(good_numbers))
        self.assertEqual(set(errors), {200_000, 200_500})
        self.assertIn("保留号 200000", errors[200_000])
        # Good rows still round-trip.
        for number, pseudo in results.items():
            self.assertEqual(self.lib.decode(VERSION_V1, pseudo), number)

    def test_version_rotation_and_cross_batch_recovery_after_reload(self):
        old_batch = [
            self.lib.export_record(VERSION_V1, n)
            for n in (200_002, 200_100, 200_499, 200_501, 200_998)
        ]

        # New business period: reserved area and key both change -> new version.
        self.lib.add_version(VERSION_V2, LO, HI, RESERVED_V2, key=KEY_V2)
        new_batch = [
            self.lib.export_record(VERSION_V2, n)
            for n in (200_002, 200_101, 200_499, 200_501, 200_998)
        ]
        # 200_100 is reserved under v2 but was assignable under v1.
        with self.assertRaises(ReservedNumberError):
            self.lib.encode(VERSION_V2, 200_100)
        self.assertIsInstance(self.lib.encode(VERSION_V1, 200_100), int)

        # Persist the registry and reload it in a fresh library (new process).
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "version-store.json"
            self.lib.save(path)
            reloaded = PseudonymLibrary.load(path)
            # The on-disk store is plain JSON with version tags and synthetic keys.
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(
                {v["version"] for v in data["versions"]},
                {VERSION_V1, VERSION_V2},
            )

        # Both batches reconcile, each via its own original version.
        for record in old_batch:
            self.assertEqual(reloaded.restore_record(record), record["original"])
        for record in new_batch:
            self.assertEqual(reloaded.restore_record(record), record["original"])

        # Old and new versions produce different pseudonyms for the same number.
        old_p = next(r["pseudonym"] for r in old_batch if r["original"] == 200_002)
        new_p = next(r["pseudonym"] for r in new_batch if r["original"] == 200_002)
        self.assertNotEqual(old_p, new_p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
