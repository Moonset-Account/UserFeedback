"""Conflict resolution and provenance edge cases."""

import unittest

from identity_review import (
    ManualCorrection,
    Record,
    Source,
    Status,
    load_rules,
    review,
)

RULES = load_rules(
    {
        "name_transliterations": {"wei zhang": ["wei chang"]},
        "day_month_swap_marker": "DOB_DM_SWAP",
    }
)


def rec(rid, source, **fields):
    markers = fields.pop("_markers", frozenset())
    return Record(record_id=rid, source=source, fields=fields, markers=markers)


class ConflictTests(unittest.TestCase):
    def test_same_certificate_different_birthday_is_pending_conflict(self):
        result = review(
            [
                rec(
                    "iss-1",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB1234",
                    birthday="1985-03-09",
                ),
                rec(
                    "scan-1",
                    Source.SCAN,
                    name="Wei Chang",
                    certificate_id="AB1234",
                    birthday="1990-07-01",
                ),
            ],
            RULES,
        )
        self.assertEqual(result.confirmed, ())
        subject = result.pending[0]
        self.assertIn("conflict_resolution", subject.missing_evidence)
        self.assertIn("birthday", subject.conflicts)
        # Still safe: pair shown is the issuer's own, not a splice.
        self.assertEqual(subject.provenance["birthday"].record_id, "iss-1")

    def test_same_certificate_different_name_is_pending_conflict(self):
        result = review(
            [
                rec(
                    "iss-1",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB1234",
                    birthday="1985-03-09",
                ),
                rec("scan-1", Source.SCAN, name="Li Ming", certificate_id="AB1234"),
            ],
            RULES,
        )
        subject = result.all_subjects()[0]
        self.assertIn("name", subject.conflicts)
        self.assertIn("conflict_resolution", subject.missing_evidence)

    def test_conflict_does_not_leak_other_record_fields(self):
        result = review(
            [
                rec(
                    "iss-1",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB1234",
                    birthday="1985-03-09",
                ),
                rec("scan-1", Source.SCAN, name="Li Ming", birthday="2001-02-03"),
            ],
            RULES,
        )
        # Different names, no shared cert -> distinct subjects.
        self.assertEqual(len(result.all_subjects()), 2)
        for subject in result.all_subjects():
            self.assertLessEqual(len(subject.record_ids), 1)


class CorrectionOnIssuerTests(unittest.TestCase):
    def test_repairing_existing_issuer_field_keeps_pair_on_one_record(self):
        records = [
            rec(
                "iss-1",
                Source.ISSUER,
                name="Wei Chang",
                certificate_id="AB-1234",
                birthday="1985-03-09",
            )
        ]
        corrections = [
            ManualCorrection(
                correction_id="fix-1",
                target_record_id="iss-1",
                designated_field="certificate_id",
                fields={"certificate_id": "AB-1234"},
            )
        ]
        result = review(records, RULES, corrections)
        self.assertEqual(len(result.confirmed), 1)
        subject = result.confirmed[0]
        self.assertEqual(
            subject.provenance["certificate_id"].correction_id, "fix-1"
        )

    def test_correction_recorded_in_observations(self):
        records = [
            rec("m1", Source.MANUAL, name="Wei Chang", certificate_id="BAD")
        ]
        corrections = [
            ManualCorrection(
                correction_id="fix-m1",
                target_record_id="m1",
                designated_field="certificate_id",
                fields={"certificate_id": "AB1234"},
            )
        ]
        result = review(records, RULES, corrections)
        subject = result.pending[0]
        matching = [
            o for o in subject.observations if o.field == "certificate_id"
        ]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0].raw_value, "AB1234")
        self.assertEqual(matching[0].correction_id, "fix-m1")

    def test_two_designated_corrections_apply_to_their_own_fields(self):
        records = [
            rec("iss-1", Source.ISSUER, name="Wei Chang", certificate_id="AB-1234")
        ]
        corrections = [
            ManualCorrection(
                correction_id="fix-name",
                target_record_id="iss-1",
                designated_field="name",
                fields={"name": "Wei Chang"},
            ),
            ManualCorrection(
                correction_id="fix-dob",
                target_record_id="iss-1",
                designated_field="birthday",
                fields={"birthday": "1985-03-09"},
            ),
        ]
        result = review(records, RULES, corrections)
        subject = result.pending[0]
        # Both fields were missing natively, so the pair is still not
        # issuer-attested.
        self.assertIn("issuer_attested_pair", subject.missing_evidence)
        self.assertEqual(subject.provenance["birthday"].correction_id, "fix-dob")


class PairingBoundaryTests(unittest.TestCase):
    def test_manual_full_pair_with_issuer_cert_only_stays_pending(self):
        # A manual record happens to carry both fields, but the issuer record
        # only carries the certificate.  The pair is not issuer-attested.
        result = review(
            [
                rec(
                    "manual-1",
                    Source.MANUAL,
                    name="Wei Chang",
                    certificate_id="AB1234",
                    birthday="1985-03-09",
                ),
                rec("iss-1", Source.ISSUER, name="Wei Chang", certificate_id="AB1234"),
            ],
            RULES,
        )
        self.assertEqual(result.confirmed, ())
        subject = result.pending[0]
        self.assertEqual(set(subject.record_ids), {"manual-1", "iss-1"})
        self.assertIn("issuer_attested_pair", subject.missing_evidence)
        # The manual record's own pair may be shown together, but it proves
        # nothing about issuer attestation.
        self.assertTrue(subject.document_complete)

    def test_old_spelling_dedup_holds_even_when_pending(self):
        result = review(
            [
                rec("old", Source.SCAN, name="Wei Chang", certificate_id="AB1234"),
                rec("new", Source.MANUAL, name="Wei Zhang", certificate_id="AB1234"),
            ],
            RULES,
        )
        # One subject, not two, though neither record is issuer-attested.
        self.assertEqual(len(result.all_subjects()), 1)
        subject = result.all_subjects()[0]
        self.assertEqual(subject.record_ids, ("new", "old"))
        self.assertEqual(subject.status, Status.PENDING)
        self.assertIn("issuer_attested_pair", subject.missing_evidence)


if __name__ == "__main__":
    unittest.main()
