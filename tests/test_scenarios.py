"""Boundary and interleaving scenarios for the identity review desk."""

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
        "character_aliases": {"a": ["á", "à"], "o": ["ö"]},
        "day_month_swap_marker": "DOB_DM_SWAP",
    }
)


def rec(rid, source, **fields):
    markers = fields.pop("_markers", frozenset())
    return Record(record_id=rid, source=source, fields=fields, markers=markers)


class DayMonthSwapTests(unittest.TestCase):
    def test_ambiguous_birthday_blocks_confirmation(self):
        result = review(
            [
                rec(
                    "iss-1",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB1234",
                    birthday="05/03/1990",
                    _markers=frozenset({"DOB_DM_SWAP"}),
                )
            ],
            RULES,
        )
        self.assertEqual(result.confirmed, ())
        subject = result.pending[0]
        self.assertIn("unambiguous_birthday", subject.missing_evidence)
        self.assertEqual(
            subject.ambiguous_birthdays, ("1990/03/05", "1990/05/03")
        )
        # Ambiguous value is not published as a single resolved birthday.
        self.assertNotIn("birthday", subject.resolved_fields)
        self.assertIn("certificate_id", subject.resolved_fields)

    def test_ambiguous_birthday_matches_either_reading(self):
        # A scan without the marker carries the unambiguous reading 1990/05/03;
        # it must be compatible with the ambiguous issuer record.
        result = review(
            [
                rec(
                    "iss-1",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB1234",
                    birthday="05/03/1990",
                    _markers=frozenset({"DOB_DM_SWAP"}),
                ),
                rec("scan-1", Source.SCAN, name="Wei Chang", birthday="1990-05-03"),
            ],
            RULES,
        )
        subjects = result.all_subjects()
        self.assertEqual(len(subjects), 1)
        self.assertEqual(subjects[0].record_ids, ("iss-1", "scan-1"))

    def test_conflicting_birthday_splits_same_name_candidates(self):
        result = review(
            [
                rec("iss-a", Source.ISSUER, name="Wei Chang", birthday="1985-03-09"),
                rec("iss-b", Source.ISSUER, name="Wei Chang", birthday="1990-07-01"),
            ],
            RULES,
        )
        self.assertEqual(len(result.pending), 2)
        for subject in result.pending:
            self.assertEqual(len(subject.record_ids), 1)


class InterleavedDeskTests(unittest.TestCase):
    def test_mixed_sources_for_one_person_use_issuer_pair_only(self):
        records = [
            rec("scan-1", Source.SCAN, name="Wei Chang", birthday="1985-03-09"),
            rec(
                "iss-1",
                Source.ISSUER,
                name="Wei Zhang",
                certificate_id="AB-1234",
                birthday="1985-03-09",
            ),
            rec("manual-1", Source.MANUAL, name="Weizhang", certificate_id="ab1234"),
        ]
        result = review(records, RULES)
        self.assertEqual(len(result.all_subjects()), 1)
        subject = result.all_subjects()[0]
        self.assertEqual(subject.status, Status.CONFIRMED)
        self.assertEqual(
            set(subject.record_ids), {"scan-1", "iss-1", "manual-1"}
        )
        # Pair fields come from the issuer record.
        self.assertEqual(subject.provenance["certificate_id"].record_id, "iss-1")
        self.assertEqual(subject.provenance["birthday"].record_id, "iss-1")
        self.assertEqual(
            {s for s in subject.sources},
            {Source.SCAN, Source.ISSUER, Source.MANUAL},
        )

    def test_two_people_same_name_interleaved_with_shared_spelling(self):
        # Alice and Bob share a name. Scans, issuer records and a correction are
        # interleaved. The engine must keep two subjects and never cross-fill.
        records = [
            rec("a-scan", Source.SCAN, name="Li Ming"),
            rec(
                "a-iss",
                Source.ISSUER,
                name="Lee Ming",
                certificate_id="LM-001",
                birthday="1970-01-02",
            ),
            rec("b-scan", Source.SCAN, name="Li Ming", birthday="1982-11-12"),
            rec(
                "b-iss",
                Source.ISSUER,
                name="Li Ming",
                certificate_id="LM-002",
                birthday="1982-11-12",
            ),
        ]
        corrections = [
            ManualCorrection(
                correction_id="fix-b-name",
                target_record_id="b-scan",
                designated_field="name",
                fields={"name": "Li Ming"},
            )
        ]
        result = review(records, RULES, corrections)
        self.assertEqual(len(result.confirmed), 2)
        by_cert = {s.resolved_fields["certificate_id"]: s for s in result.confirmed}
        self.assertEqual(set(by_cert), {"lm001", "lm002"})
        # each subject kept its own birthday
        self.assertEqual(by_cert["lm001"].resolved_fields["birthday"], "1970/01/02")
        self.assertEqual(by_cert["lm002"].resolved_fields["birthday"], "1982/11/12")
        # The name-only scan fits both people equally, so it must NOT be glued to
        # either; it stays a separate pending candidate.
        for subject in result.confirmed:
            self.assertNotIn("a-scan", subject.record_ids)
        pending_ids = {rid for s in result.pending for rid in s.record_ids}
        self.assertIn("a-scan", pending_ids)
        a_scan = next(s for s in result.pending if "a-scan" in s.record_ids)
        self.assertIn("certificate_id", a_scan.missing_evidence)
        self.assertIn("birthday", a_scan.missing_evidence)

    def test_correction_on_one_person_does_not_touch_the_other(self):
        records = [
            rec(
                "a-iss",
                Source.ISSUER,
                name="Li Ming",
                certificate_id="LM-001",
                birthday="1970-01-02",
            ),
            rec(
                "b-iss",
                Source.ISSUER,
                name="Li Ming",
                certificate_id="LM-002",
                birthday="1982-11-12",
            ),
        ]
        corrections = [
            ManualCorrection(
                correction_id="fix-a",
                target_record_id="a-iss",
                designated_field="birthday",
                fields={"birthday": "1970-02-01"},
            )
        ]
        result = review(records, RULES, corrections)
        by_cert = {s.resolved_fields["certificate_id"]: s for s in result.all_subjects()}
        self.assertEqual(by_cert["lm001"].resolved_fields["birthday"], "1970/02/01")
        self.assertEqual(by_cert["lm002"].resolved_fields["birthday"], "1982/11/12")


class EmptyAndEdgeTests(unittest.TestCase):
    def test_empty_input(self):
        result = review([])
        self.assertEqual(result.confirmed, ())
        self.assertEqual(result.pending, ())
        self.assertEqual(result.notes, ())

    def test_record_with_only_name_is_pending_with_two_missing(self):
        result = review([rec("m1", Source.MANUAL, name="Wei Chang")], RULES)
        subject = result.pending[0]
        self.assertIn("certificate_id", subject.missing_evidence)
        self.assertIn("birthday", subject.missing_evidence)
        self.assertIn("issuer_attested_pair", subject.missing_evidence)

    def test_to_dict_is_json_shaped(self):
        import json

        result = review(
            [
                rec(
                    "iss-1",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB1234",
                    birthday="1985-03-09",
                )
            ],
            RULES,
        )
        payload = result.to_dict()
        # Round-trips through JSON without custom encoders.
        encoded = json.dumps(payload)
        self.assertIn("confirmed", encoded)
        self.assertEqual(payload["confirmed"][0]["status"], "confirmed")

    def test_extra_fields_are_recorded_but_not_matched(self):
        result = review(
            [
                rec(
                    "iss-1",
                    Source.ISSUER,
                    name="Wei Chang",
                    certificate_id="AB1234",
                    birthday="1985-03-09",
                    nationality="CN",
                )
            ],
            RULES,
        )
        subject = result.confirmed[0]
        obs_fields = {o.field for o in subject.observations}
        self.assertIn("nationality", obs_fields)
        self.assertNotIn("nationality", subject.resolved_fields)


if __name__ == "__main__":
    unittest.main()
