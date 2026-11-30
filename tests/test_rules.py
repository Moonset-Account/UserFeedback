"""Unit tests for rule-table driven normalisation and candidate generation."""

import unittest

from identity_review import (
    Record,
    Source,
    birthday_candidates,
    build_candidates,
    load_rules,
    normalise_birthday,
    normalise_certificate,
    normalise_name,
)
from identity_review.rules import DEFAULT_DAY_MONTH_SWAP_MARKER

RULES = load_rules(
    {
        "name_transliterations": {
            "wei zhang": ["wei chang", "weizhang"],
            "li ming": ["lee ming"],
        },
        "character_aliases": {
            "a": ["á", "à", "ä"],
            "o": ["ö", "ó"],
        },
        "day_month_swap_marker": "DOB_DM_SWAP",
    }
)


class NameNormalisationTests(unittest.TestCase):
    def test_old_and_new_spelling_share_a_canonical_form(self):
        self.assertEqual(normalise_name("Wei Chang", RULES), "wei zhang")
        self.assertEqual(normalise_name("wei zhang", RULES), "wei zhang")

    def test_character_aliases_are_folded(self):
        self.assertEqual(normalise_name("Wäi Zháng", RULES), "wai zhang")

    def test_case_width_and_separators_are_folded(self):
        self.assertEqual(normalise_name("  WEI-CHANG  ", RULES), "wei zhang")
        # Full-width characters fold via NFKC.
        self.assertEqual(normalise_name("Ｌｉ Ｍｉｎｇ", RULES), "li ming")

    def test_unknown_spelling_is_only_generically_folded(self):
        self.assertEqual(normalise_name("Someone Else", RULES), "someone else")


class CertificateNormalisationTests(unittest.TestCase):
    def test_case_and_separators_fold_but_leading_zeros_survive(self):
        self.assertEqual(normalise_certificate(" ab-12 34 "), "ab1234")
        self.assertEqual(normalise_certificate("0012345"), "0012345")
        self.assertNotEqual(normalise_certificate("0012345"), "12345")


class BirthdayTests(unittest.TestCase):
    def test_numeric_formats_fold_to_iso_like(self):
        self.assertEqual(normalise_birthday("1985-03-09"), "1985/03/09")
        self.assertEqual(normalise_birthday("09/03/1985"), "1985/03/09")

    def test_ambiguous_numeric_date_yields_two_candidates(self):
        record = Record(
            record_id="r-dob",
            source=Source.SCAN,
            fields={"birthday": "05/03/1990"},
            markers=frozenset({"DOB_DM_SWAP"}),
        )
        candidates = build_candidates(record, RULES)
        self.assertEqual(candidates.birthdays, ("1990/03/05", "1990/05/03"))

    def test_without_marker_only_one_candidate(self):
        record = Record(
            record_id="r-dob2",
            source=Source.SCAN,
            fields={"birthday": "05/03/1990"},
        )
        candidates = build_candidates(record, RULES)
        self.assertEqual(candidates.birthdays, ("1990/03/05",))

    def test_swap_marker_only_applies_to_swappable_dates(self):
        # Month would be invalid after swapping (13), so one reading survives.
        readings = birthday_candidates(
            "13/02/1990", RULES, frozenset({"DOB_DM_SWAP"})
        )
        self.assertEqual(readings, ("1990/02/13",))

    def test_default_marker_name(self):
        rules = load_rules(None)
        self.assertEqual(rules.day_month_swap_marker, DEFAULT_DAY_MONTH_SWAP_MARKER)


class CandidateRecordingTests(unittest.TestCase):
    def test_candidates_expose_all_tokens(self):
        record = Record(
            record_id="r1",
            source=Source.MANUAL,
            fields={
                "name": "Wei Chang",
                "certificate_id": "AB-1234",
                "birthday": "1985-03-09",
            },
        )
        candidates = build_candidates(record, RULES)
        self.assertEqual(candidates.canonical_name, "wei zhang")
        self.assertEqual(candidates.certificate_id, "ab1234")
        self.assertEqual(candidates.birthdays, ("1985/03/09",))
        self.assertEqual(candidates.raw_name, "Wei Chang")


if __name__ == "__main__":
    unittest.main()
