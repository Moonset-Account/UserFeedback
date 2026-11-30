"""Release cascades: a failing release must restore the suspension above it.

The spec's explicit requirement: *若解除指令失效会使上一级暂停恢复* — when a
release directive itself stops having effect, the suspension it had lifted comes
back.  "Taking effect" has three independent failure modes, all of which must
restore the lower state:

1. the release **lapses** (``expiry_at``);
2. the release is **itself released** (a release of a release);
3. the release never became **actionable** for that item (late receipt).
"""

from __future__ import annotations

import unittest

import support
from support import D, I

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


def engine_for(directives, item="ORIG"):
    inst = Institution("SH", "Asia/Shanghai", Calendar("SH"))
    docs = {"ORIG": Document("ORIG", "SH")}
    return Engine(Corpus(docs, {"SH": inst}, directives))


HOLD = Directive(
    "HOLD", "preserve", "ORIG",
    effective_at=I("2026-01-01T00:00:00+08:00"),
    hold_through=D("2026-06-30"),
)


def release(release_id, target, eff, expiry=None, received=None):
    return Directive(
        release_id, "release", "ORIG", target=target,
        effective_at=eff, expiry_at=expiry, received_at=received,
    )


class ReleaseCascadeTest(unittest.TestCase):
    def test_release_lapses_and_hold_returns(self):
        rel = release("REL", "HOLD", I("2026-02-01T00:00:00+08:00"),
                      expiry=I("2026-03-01T00:00:00+08:00"))
        engine = engine_for([HOLD, rel])

        during = engine.verdict("ORIG", I("2026-02-15T00:00:00+00:00"))
        self.assertEqual(during.status, STATUS_CLEAR)

        after = engine.verdict("ORIG", I("2026-03-05T00:00:00+00:00"))
        self.assertEqual(after.status, STATUS_PRESERVED)
        self.assertEqual(after.obstructions[0].directive_id, "HOLD")
        reasons = {r.directive_id: r.ineffective_reason for r in after.releases}
        self.assertIn("lapsed", reasons["REL"])

    def test_release_of_release_restores_suspension(self):
        rel1 = release("REL-1", "HOLD", I("2026-02-01T00:00:00+08:00"))
        rel2 = release("REL-2", "REL-1", I("2026-02-10T00:00:00+08:00"),
                       expiry=I("2026-02-20T00:00:00+08:00"))
        engine = engine_for([HOLD, rel1, rel2])

        # rel1 active, rel2 not yet effective -> hold released
        self.assertEqual(
            engine.verdict("ORIG", I("2026-02-05T00:00:00+00:00")).status, STATUS_CLEAR
        )
        # rel2 active -> it un-releases rel1 -> rel1 is a live release again -> hold back
        between = engine.verdict("ORIG", I("2026-02-15T00:00:00+00:00"))
        self.assertEqual(between.status, STATUS_PRESERVED)
        self.assertEqual(between.obstructions[0].directive_id, "HOLD")
        # rel2 lapses -> rel1 becomes live again
        self.assertEqual(
            engine.verdict("ORIG", I("2026-02-25T00:00:00+00:00")).status, STATUS_CLEAR
        )

    def test_late_receipt_makes_release_ineffective(self):
        rel = release(
            "REL", "HOLD", I("2026-02-01T00:00:00+08:00"),
            received=I("2026-02-10T00:00:00+08:00"),
        )
        engine = engine_for([HOLD, rel])
        # Effective on the 1st, but not received until the 10th: the hold
        # therefore stays in force until the receipt.
        self.assertEqual(
            engine.verdict("ORIG", I("2026-02-05T00:00:00+00:00")).status, STATUS_PRESERVED
        )
        self.assertEqual(
            engine.verdict("ORIG", I("2026-02-11T00:00:00+00:00")).status, STATUS_CLEAR
        )

    def test_deep_cascade_alternates(self):
        rel1 = release("R1", "HOLD", I("2026-02-01T00:00:00+08:00"))
        rel2 = release("R2", "R1", I("2026-03-01T00:00:00+08:00"))
        rel3 = release("R3", "R2", I("2026-04-01T00:00:00+08:00"),
                       expiry=I("2026-05-01T00:00:00+08:00"))
        engine = engine_for([HOLD, rel1, rel2, rel3])
        expectations = {
            "2026-02-15T00:00:00+00:00": STATUS_CLEAR,      # R1
            "2026-03-15T00:00:00+00:00": STATUS_PRESERVED,  # R2 cancels R1
            "2026-04-15T00:00:00+00:00": STATUS_CLEAR,      # R3 cancels R2
            "2026-05-15T00:00:00+00:00": STATUS_PRESERVED,  # R3 lapsed -> R2 live again
        }
        for obs, expected in expectations.items():
            with self.subTest(obs=obs):
                self.assertEqual(engine.verdict("ORIG", I(obs)).status, expected)


class IndefiniteHoldTest(unittest.TestCase):
    def test_renewing_an_indefinite_hold_cannot_make_it_finite(self):
        indefinite = Directive("H", "preserve", "ORIG",
                               effective_at=I("2026-01-01T00:00:00+08:00"))
        renewal = Directive("E", "extend", "ORIG", target="H",
                            effective_at=I("2026-02-01T00:00:00+08:00"),
                            hold_through=D("2026-03-01"))
        engine = engine_for([indefinite, renewal])
        v = engine.verdict("ORIG", I("2026-02-15T00:00:00+00:00"))
        self.assertEqual(v.status, "undetermined")
        self.assertIsNone(v.earliest_transfer)
        self.assertIn("E", v.obstructions[0].drivers)


if __name__ == "__main__":
    unittest.main()
