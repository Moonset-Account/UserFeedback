"""Normal path: a single hold, a renewal, and a clean release."""

from __future__ import annotations

import unittest

import support
from support import I

from preservation import (
    STATUS_CLEAR,
    STATUS_PRESERVED,
    Calendar,
    Corpus,
    Directive,
    Document,
    Engine,
    Institution,
)


def build(extra_directives=()):
    cal = Calendar("SH", holidays=[], makeup_workdays=[])
    inst = Institution("SH", "Asia/Shanghai", cal)
    docs = {"ORIG": Document("ORIG", "SH")}
    directives = [
        Directive(
            "H-old",
            "preserve",
            "ORIG",
            effective_at=I("2026-01-01T00:00:00+08:00"),
            hold_through=support.D("2026-03-01"),
        ),
        Directive(
            "H-new",
            "preserve",
            "ORIG",
            effective_at=I("2026-03-01T00:00:00+08:00"),
            hold_through=support.D("2026-04-01"),
            issued_index=1,
        ),
    ]
    return Engine(Corpus(docs, {"SH": inst}, directives + list(extra_directives)))


class SingleHoldTest(unittest.TestCase):
    def test_hold_controls_earliest_transfer(self):
        engine = build()
        verdict = engine.verdict("ORIG", I("2026-02-01T00:00:00+00:00"))
        self.assertEqual(verdict.status, STATUS_PRESERVED)
        # hold_through 2026-03-01 is a Sunday; first working day after it is
        # Monday 2026-03-02, so the item moves at 00:00 +08:00 that day.
        self.assertEqual(verdict.earliest_transfer, I("2026-03-01T16:00:00Z"))
        self.assertEqual(verdict.obstructions[0].directive_id, "H-old")

    def test_before_hold_effective_item_is_free(self):
        engine = build()
        verdict = engine.verdict("ORIG", I("2025-12-31T12:00:00+08:00"))
        self.assertEqual(verdict.status, STATUS_CLEAR)
        self.assertTrue(verdict.transferable)

    def test_new_hold_supersedes_old_after_effective(self):
        engine = build()
        verdict = engine.verdict("ORIG", I("2026-03-15T00:00:00+00:00"))
        self.assertEqual(verdict.status, STATUS_PRESERVED)
        self.assertEqual(verdict.obstructions[0].directive_id, "H-new")
        # 2026-04-01 is a Wednesday; the item moves at 00:00 +08:00 on the 2nd.
        self.assertEqual(verdict.earliest_transfer, I("2026-04-01T16:00:00Z"))

    def test_release_clears_hold_on_its_effective_day(self):
        release = Directive(
            "REL-1",
            "release",
            "ORIG",
            target="H-old",
            effective_at=I("2026-02-10T00:00:00+08:00"),
        )
        engine = build([release])
        before = engine.verdict("ORIG", I("2026-02-09T23:59:00+08:00"))
        after = engine.verdict("ORIG", I("2026-02-10T00:00:00+08:00"))
        self.assertEqual(before.status, STATUS_PRESERVED)
        self.assertEqual(after.status, STATUS_CLEAR)
        self.assertEqual(after.earliest_transfer, I("2026-02-10T00:00:00+08:00"))

    def test_verdict_is_serialisable(self):
        verdict = build().verdict("ORIG", I("2026-02-01T00:00:00+00:00"))
        payload = verdict.to_dict()
        self.assertEqual(payload["item_id"], "ORIG")
        self.assertEqual(payload["status"], STATUS_PRESERVED)
        self.assertEqual(payload["earliest_transfer"], "2026-03-01T16:00:00+00:00")
        self.assertIn("explain", dir(verdict))
        self.assertIn("H-old", verdict.explain())

    def test_expiry_caps_a_longer_term(self):
        # A hold that says "through 01 Apr" but lapses on 01 Feb stops
        # protecting at the lapse, not at the stated term.
        inst = Institution("SH", "Asia/Shanghai", Calendar("SH"))
        docs = {"ORIG": Document("ORIG", "SH")}
        hold = Directive(
            "H", "preserve", "ORIG",
            effective_at=I("2026-01-01T00:00:00+08:00"),
            hold_through=support.D("2026-04-01"),
            expiry_at=I("2026-02-01T00:00:00+08:00"),
        )
        engine = Engine(Corpus(docs, {"SH": inst}, [hold]))
        v = engine.verdict("ORIG", I("2026-01-10T00:00:00+00:00"))
        # 2026-02-01 00:00 +08 == 2026-01-31T16:00Z, earlier than the April term.
        self.assertEqual(v.earliest_transfer, I("2026-01-31T16:00:00Z"))


if __name__ == "__main__":
    unittest.main()
