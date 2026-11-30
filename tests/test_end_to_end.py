"""End-to-end: load a JSON case, walk its timeline, replay it historically.

This is the integration test for the whole promise of the library: given a
recorded evidence file, the same questions asked at different times — and the
same question recomputed from a cut of the record — must line up.
"""

from __future__ import annotations

import json
import unittest

import support
from support import I

from preservation import (
    STATUS_CLEAR,
    STATUS_PRESERVED,
    STATUS_UNDETERMINED,
    Calendar,
    Corpus,
    Directive,
    Document,
    Engine,
    Institution,
    load_corpus_document,
)


# A single realistic case.  Both institutions are synthetic; the calendar facts
# are made up for the test, not real statutory dates.
CASE = {
    "institutions": [
        {
            "institution_id": "COURT-BE",
            "tz": "Europe/Berlin",
            "calendar": {
                "calendar_id": "BE",
                "holidays": ["2026-01-01"],
                "makeup_workdays": [],
                "extra_closures": [],
            },
        },
        {
            "institution_id": "REG-CN",
            "tz": "Asia/Shanghai",
            "calendar": {
                "calendar_id": "CN",
                "holidays": [],
                "makeup_workdays": ["2026-01-24"],
                "extra_closures": [],
            },
        },
    ],
    "documents": [
        {"item_id": "orig", "institution": "COURT-BE"},
        {
            "item_id": "copy",
            "institution": "REG-CN",
            "copied_from": "orig",
            "copy_established_at": "2026-01-12T09:00:00+01:00",
        },
    ],
    "directives": [
        {
            "directive_id": "BE-001",
            "kind": "preserve",
            "source_item": "orig",
            "effective_at": "2026-01-02",
            "hold_through": "2026-02-27",
            "received_at": "2026-01-03T10:00:00+01:00",
            "issued_index": 1,
            "note": "initial preservation order",
        },
        {
            "directive_id": "CN-EXT-9",
            "kind": "extend",
            "source_item": "orig",
            "accessor": "copy",
            "issuer": "REG-CN",
            "target": "BE-001",
            "effective_at": "2026-01-20T00:00:00+08:00",
            "received_at": "2026-02-02T09:00:00+08:00",
            "hold_through": "2026-03-20",
            "issued_index": 2,
            "note": "regional renewal, delivered late",
        },
    ],
}


class JsonCaseTest(unittest.TestCase):
    def setUp(self):
        self.corpus = load_corpus_document(json.dumps(CASE))
        self.engine = Engine(self.corpus)

    def test_original_is_held_until_local_bound(self):
        # 2026-02-27 is a Friday, so a Berlin hold "through" it runs out at the
        # end of the day; the following weekend pushes the first working day to
        # Monday 2026-03-02, whose 00:00 +01:00 is 2026-03-01T23:00Z.
        v = self.engine.verdict("orig", I("2026-02-01T00:00:00+00:00"))
        self.assertEqual(v.status, STATUS_PRESERVED)
        self.assertEqual(v.earliest_transfer, I("2026-03-01T23:00:00Z"))

    def test_copy_ignores_extend_until_received(self):
        # The extend is addressed to `copy` but only received 2026-02-02.
        before = self.engine.verdict("copy", I("2026-01-25T00:00:00+00:00"))
        self.assertEqual(before.obstructions[0].directive_id, "BE-001")
        self.assertEqual(before.obstructions[0].drivers, ())
        after = self.engine.verdict("copy", I("2026-02-10T00:00:00+00:00"))
        self.assertIn("CN-EXT-9", after.obstructions[0].drivers)

    def test_original_is_unaffected_by_the_copy_override(self):
        v = self.engine.verdict("orig", I("2026-02-10T00:00:00+00:00"))
        self.assertEqual(v.obstructions[0].drivers, ())

    def test_copy_bound_follows_shanghai_calendar(self):
        # hold_through 2026-03-20 (Fri) in Shanghai; Sat 21 is a normal weekend
        # day here (the makeup day is 01-24), so Monday 23 00:00 +08 = 03-22T16Z.
        v = self.engine.verdict("copy", I("2026-03-01T00:00:00+00:00"))
        self.assertEqual(v.earliest_transfer, I("2026-03-22T16:00:00Z"))

    def test_timeline_is_monotone_in_time(self):
        timeline = self.engine.timeline("copy")
        observations = [v.observation for v in timeline]
        self.assertEqual(observations, sorted(observations))
        # The answer must eventually settle to clear once every hold has passed.
        last = timeline[-1]
        self.assertEqual(last.status, STATUS_CLEAR)

    def test_replay_every_timeline_point_matches(self):
        for verdict in self.engine.timeline("copy"):
            at = verdict.observation
            with self.subTest(at=at.isoformat()):
                self.assertTrue(self.engine.assert_recomputable("copy", at))

    def test_recompute_flag_is_set(self):
        v = self.engine.verdict("orig", I("2026-02-01T00:00:00+00:00"),
                                verify_recomputable=True)
        self.assertTrue(v.recomputable)


class OpenEndedTest(unittest.TestCase):
    def test_no_bound_and_no_expiry_is_undetermined(self):
        case = {
            "institutions": [{"institution_id": "X", "tz": "UTC", "calendar": {"calendar_id": "X"}}],
            "documents": [{"item_id": "a", "institution": "X"}],
            "directives": [
                {"directive_id": "H", "kind": "preserve", "source_item": "a",
                 "effective_at": "2026-01-01T00:00:00+00:00"},
            ],
        }
        engine = Engine(load_corpus_document(json.dumps(case)))
        v = engine.verdict("a", I("2026-06-01T00:00:00+00:00"))
        self.assertEqual(v.status, STATUS_UNDETERMINED)
        self.assertIsNone(v.earliest_transfer)
        self.assertTrue(v.undetermined_reasons)

    def test_expiry_bounds_an_otherwise_open_hold(self):
        case = {
            "institutions": [{"institution_id": "X", "tz": "UTC", "calendar": {"calendar_id": "X"}}],
            "documents": [{"item_id": "a", "institution": "X"}],
            "directives": [
                {"directive_id": "H", "kind": "preserve", "source_item": "a",
                 "effective_at": "2026-01-01T00:00:00+00:00",
                 "expiry_at": "2026-07-01T00:00:00+00:00"},
            ],
        }
        engine = Engine(load_corpus_document(json.dumps(case)))
        v = engine.verdict("a", I("2026-06-01T00:00:00+00:00"))
        self.assertEqual(v.status, STATUS_PRESERVED)
        self.assertEqual(v.earliest_transfer, I("2026-07-01T00:00:00Z"))


class CutCorpusTest(unittest.TestCase):
    def test_cut_drops_orphaned_transitive_dependents(self):
        """A directive whose target's own target was cut must itself be dropped.

        Regression: a cutoff that removes a hold but keeps a release of that
        hold, while a further release of *that* release survives, used to leave
        a dangling target in the replay corpus.
        """
        from preservation import cut_corpus

        inst = Institution("X", "UTC", Calendar("X"))
        docs = {"a": Document("a", "X")}
        directives = [
            Directive("H", "preserve", "a", effective_at=I("2026-01-10T00:00:00Z")),
            Directive("R1", "release", "a", target="H",
                      effective_at=I("2026-01-20T00:00:00Z")),
            Directive("R2", "release", "a", target="R1",
                      effective_at=I("2026-01-15T00:00:00Z")),
        ]
        corpus = Corpus(docs, {"X": inst}, directives)
        # Cut at 01-18: H and R2 are actionable, R1 is not.  R2 targets R1,
        # which is gone, so R2 must be dropped too.
        reduced = cut_corpus(corpus, I("2026-01-18T00:00:00Z"))
        remaining = {d.directive_id for d in reduced.all_directives()}
        self.assertEqual(remaining, {"H"})
        # And the reduced corpus is a valid engine input (no dangling target).
        Engine(reduced)


if __name__ == "__main__":
    unittest.main()
