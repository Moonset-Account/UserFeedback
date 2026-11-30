"""End-to-end tests for the identity review engine."""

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
        "name_transliterations": {
            "wei zhang": ["wei chang", "weizhang"],
            "li ming": ["lee ming"],
        },
        "character_aliases": {"a": ["á", "à"]},
        "day_month_swap_marker": "DOB_DM_SWAP",
    }
)


def rec(rid, source, **fields):
    markers = fields.pop("_markers", frozenset())
    return Record(record_id=rid, source=source, fields=fields, markers=markers)


class ConfirmationTests(unittest.TestCase):
    def test_single_issuer_record_with_pair_is_confirmed(self):
        result = review(
            [
                rec(
                    "issuer-1",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB-1234",
                    birthday="1985-03-09",
                )
            ],
            RULES,
        )
        self.assertEqual(len(result.confirmed), 1)
        self.assertEqual(result.pending, ())
        subject = result.confirmed[0]
        self.assertEqual(subject.status, Status.CONFIRMED)
        self.assertEqual(subject.name, "wei zhang")
        self.assertEqual(subject.resolved_fields["certificate_id"], "ab1234")
        self.assertEqual(subject.resolved_fields["birthday"], "1985/03/09")
        self.assertEqual(subject.missing_evidence, ())
        self.assertTrue(subject.document_complete)

    def test_provenance_records_each_field_source(self):
        result = review(
            [
                rec(
                    "r1",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB1234",
                    birthday="1985-03-09",
                )
            ],
            RULES,
        )
        prov = result.confirmed[0].provenance
        self.assertEqual(prov["name"].source, Source.ISSUER)
        self.assertEqual(prov["certificate_id"].raw_value, "AB1234")
        self.assertEqual(prov["birthday"].record_id, "r1")

    def test_non_issuer_pair_is_pending(self):
        result = review(
            [
                rec(
                    "manual-1",
                    Source.MANUAL,
                    name="Wei Chang",
                    certificate_id="AB-1234",
                    birthday="1985-03-09",
                )
            ],
            RULES,
        )
        self.assertEqual(result.confirmed, ())
        self.assertEqual(len(result.pending), 1)
        self.assertIn("issuer_attested_pair", result.pending[0].missing_evidence)


class AntiStitchingTests(unittest.TestCase):
    def test_certificate_and_birthday_from_separate_records_are_not_combined(self):
        result = review(
            [
                rec("scan-cert", Source.SCAN, name="Wei Chang", certificate_id="AB1234"),
                rec("scan-dob", Source.SCAN, name="Wei Chang", birthday="1985-03-09"),
            ],
            RULES,
        )
        # Homogeneous sources cannot produce an issuer pair, so nothing confirms.
        self.assertEqual(result.confirmed, ())
        self.assertEqual(len(result.pending), 1)
        subject = result.pending[0]
        self.assertEqual(subject.record_ids, ("scan-cert", "scan-dob"))
        # The defining invariant: the certificate/birthday pair is never shown
        # together unless one record supplies both.
        self.assertFalse(
            {"certificate_id", "birthday"} <= set(subject.resolved_fields)
        )
        self.assertIn("birthday", subject.blocked_fields)
        self.assertFalse(subject.document_complete)
        self.assertIn("issuer_attested_pair", subject.missing_evidence)

    def test_pair_never_assembled_even_when_each_half_is_issuer_attested(self):
        # The certificate is issuer-attested on one record and the birthday on
        # another.  They must not be spliced into a confirmed document.
        result = review(
            [
                rec("iss-a", Source.ISSUER, name="Wei Chang", certificate_id="AB1234"),
                rec(
                    "iss-b",
                    Source.ISSUER,
                    name="Wei Chang",
                    birthday="1985-03-09",
                ),
            ],
            RULES,
        )
        self.assertEqual(result.confirmed, ())
        subject = result.pending[0]
        self.assertFalse(
            {"certificate_id", "birthday"} <= set(subject.resolved_fields)
        )
        self.assertIn("issuer_attested_pair", subject.missing_evidence)

    def test_same_name_different_people_are_never_merged(self):
        result = review(
            [
                rec(
                    "a",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB111",
                    birthday="1985-03-09",
                ),
                rec(
                    "b",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB222",
                    birthday="1990-07-01",
                ),
            ],
            RULES,
        )
        self.assertEqual(len(result.confirmed), 2)
        certs = {s.resolved_fields["certificate_id"] for s in result.confirmed}
        self.assertEqual(certs, {"ab111", "ab222"})
        # No subject leaked the other person's fields.
        for subject in result.confirmed:
            self.assertEqual(len(subject.record_ids), 1)
        self.assertTrue(any("same name" in note for note in result.notes))

    def test_certificate_less_record_not_glued_to_wrong_person(self):
        # Two people share a name; a third scan has only the name. It must not
        # be attached to either arbitrarily.
        records = [
            rec(
                "issuer-a",
                Source.ISSUER,
                name="Wei Chang",
                certificate_id="AB111",
                birthday="1985-03-09",
            ),
            rec(
                "issuer-b",
                Source.ISSUER,
                name="Wei Chang",
                certificate_id="AB222",
                birthday="1990-07-01",
            ),
            rec("scan-x", Source.SCAN, name="Wei Chang", birthday="1990-07-01"),
        ]
        result = review(records, RULES)
        # scan-x is compatible with issuer-b's birthday, so it attaches there.
        subjects = {s.resolved_fields.get("certificate_id"): s for s in result.all_subjects()}
        self.assertIn("ab222", subjects)
        self.assertEqual(set(subjects["ab222"].record_ids), {"issuer-b", "scan-x"})
        self.assertEqual(set(subjects["ab111"].record_ids), {"issuer-a"})


class OldNewSpellingTests(unittest.TestCase):
    def test_old_and_new_spelling_reported_once(self):
        result = review(
            [
                rec(
                    "old",
                    Source.SCAN,
                    name="Wei Chang",
                    certificate_id="AB1234",
                ),
                rec(
                    "new",
                    Source.ISSUER,
                    name="Wei Zhang",
                    certificate_id="AB1234",
                    birthday="1985-03-09",
                ),
            ],
            RULES,
        )
        self.assertEqual(len(result.all_subjects()), 1)
        subject = result.all_subjects()[0]
        self.assertEqual(subject.record_ids, ("new", "old"))
        self.assertEqual(subject.status, Status.CONFIRMED)
        # Both raw spellings are preserved for audit, but the name is one token.
        self.assertEqual(
            set(subject.spelling_variants), {"Wei Chang", "Wei Zhang"}
        )
        self.assertEqual(subject.name, "wei zhang")

    def test_name_aliases_collapse_without_certificate(self):
        result = review(
            [
                rec("m1", Source.MANUAL, name="Wái Zháng"),
                rec("m2", Source.MANUAL, name="Wai Zhang"),
            ],
            RULES,
        )
        self.assertEqual(len(result.pending), 1)
        self.assertEqual(result.pending[0].record_ids, ("m1", "m2"))


class CorrectionTests(unittest.TestCase):
    def test_correction_replaces_only_designated_field(self):
        records = [
            rec(
                "scan-1",
                Source.SCAN,
                name="Wei Chang",
                certificate_id="WRONG",
                birthday="1985-03-09",
            )
        ]
        correction = ManualCorrection(
            correction_id="fix-1",
            target_record_id="scan-1",
            designated_field="certificate_id",
            fields={"certificate_id": "AB1234", "birthday": "1999-01-01"},
        )
        result = review(records, RULES, [correction])
        subject = result.pending[0]
        self.assertEqual(subject.resolved_fields["certificate_id"], "ab1234")
        # The extra birthday in the correction must be ignored.
        self.assertEqual(subject.resolved_fields["birthday"], "1985/03/09")
        self.assertEqual(subject.provenance["certificate_id"].correction_id, "fix-1")
        self.assertTrue(
            any("extras ignored" in note for note in result.notes)
        )

    def test_correction_cannot_fake_issuer_attestation(self):
        records = [
            rec("issuer-1", Source.ISSUER, name="Wei Chang", certificate_id="AB1234")
        ]
        correction = ManualCorrection(
            correction_id="fix-dob",
            target_record_id="issuer-1",
            designated_field="birthday",
            fields={"birthday": "1985-03-09"},
        )
        result = review(records, RULES, [correction])
        subject = result.pending[0]
        # Birthday filled, but issuer attestation cannot come from a human edit.
        self.assertEqual(subject.resolved_fields.get("birthday"), "1985/03/09")
        self.assertIn("issuer_attested_pair", subject.missing_evidence)
        self.assertEqual(result.confirmed, ())

    def test_correction_with_unknown_record_is_ignored(self):
        correction = ManualCorrection(
            correction_id="fix-x",
            target_record_id="nope",
            designated_field="name",
            fields={"name": "Nobody"},
        )
        result = review([], RULES, [correction])
        self.assertTrue(any("unknown record" in note for note in result.notes))

    def test_correction_missing_designated_field_is_ignored(self):
        records = [rec("m1", Source.MANUAL, name="Wei Chang")]
        correction = ManualCorrection(
            correction_id="fix-y",
            target_record_id="m1",
            designated_field="name",
            fields={"birthday": "1985-03-09"},
        )
        result = review(records, RULES, [correction])
        subject = result.pending[0]
        self.assertNotIn("birthday", subject.resolved_fields)
        self.assertTrue(
            any("does not supply its designated field" in n for n in result.notes)
        )


if __name__ == "__main__":
    unittest.main()
