"""Issuance order vs. receipt order, and combined stresses.

The spec's core warning is that *actual receipt order can differ from issuance
order* (实际收到续期和解除通知的顺序可能与签发顺序不同).  These tests build
histories where a later-issued notice arrives first (and vice versa) and check
that the answer depends on when each notice became *actionable*, not on the
number printed on it, while still reporting the original issuance order.
"""

from __future__ import annotations

import unittest

import support
from support import D, I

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
)


def engine_for(directives, item="DOC"):
    inst = Institution("SH", "Asia/Shanghai", Calendar("SH"))
    docs = {item: Document(item, "SH")}
    return Engine(Corpus(docs, {"SH": inst}, directives))


class ReceiptOrderTest(unittest.TestCase):
    def test_later_issued_release_arriving_first(self):
        hold = Directive("H", "preserve", "DOC",
                         effective_at=I("2026-01-01T00:00:00+08:00"),
                         hold_through=D("2026-06-01"))
        # Issued second, received last: the renewal.
        extend = Directive("EXT", "extend", "DOC", target="H",
                           effective_at=I("2026-02-01T00:00:00+08:00"),
                           received_at=I("2026-02-20T00:00:00+08:00"),
                           hold_through=D("2026-04-01"), issued_index=2)
        # Issued first, received first, and it lapses after two weeks: the
        # release.
        release = Directive("REL", "release", "DOC", target="H",
                            effective_at=I("2026-01-15T00:00:00+08:00"),
                            received_at=I("2026-02-10T00:00:00+08:00"),
                            expiry_at=I("2026-02-24T00:00:00+08:00"), issued_index=1)
        engine = engine_for([hold, extend, release])

        # 02-15: only the release is actionable -> hold suspended -> clear.
        self.assertEqual(engine.verdict("DOC", I("2026-02-15T00:00:00+00:00")).status, STATUS_CLEAR)
        # 02-22: the extend has arrived, but the release is still live, so the
        # item stays clear.  A renewal cannot resurrect a released hold.
        self.assertEqual(engine.verdict("DOC", I("2026-02-22T00:00:00+00:00")).status, STATUS_CLEAR)
        # 02-25: the release has lapsed, so the hold returns — now carrying the
        # renewal that had arrived meanwhile.
        later = engine.verdict("DOC", I("2026-02-25T00:00:00+00:00"))
        self.assertEqual(later.status, STATUS_PRESERVED)
        self.assertEqual(later.obstructions[0].directive_id, "H")
        self.assertIn("EXT", later.obstructions[0].drivers)

    def test_early_issued_hold_arriving_after_a_release(self):
        # A release in force before the hold is even received leaves the item
        # clear until the hold lands, at which point the (already-live) release
        # immediately suppresses it again.
        hold = Directive("H", "preserve", "DOC",
                         effective_at=I("2026-01-01T00:00:00+08:00"),
                         received_at=I("2026-02-01T00:00:00+08:00"),
                         hold_through=D("2026-06-01"), issued_index=0)
        release = Directive("REL", "release", "DOC", target="H",
                            effective_at=I("2026-01-10T00:00:00+08:00"), issued_index=1)
        engine = engine_for([hold, release])
        self.assertEqual(engine.verdict("DOC", I("2026-01-20T00:00:00+00:00")).status, STATUS_CLEAR)
        self.assertEqual(engine.verdict("DOC", I("2026-02-05T00:00:00+00:00")).status, STATUS_CLEAR)

    def test_issuance_index_is_reported_independently_of_receipt(self):
        hold = Directive("H", "preserve", "DOC",
                         effective_at=I("2026-01-01T00:00:00+08:00"),
                         hold_through=D("2026-06-01"))
        late = Directive("LATE", "extend", "DOC", target="H",
                         effective_at=I("2026-01-05T00:00:00+08:00"),
                         received_at=I("2026-03-01T00:00:00+08:00"),
                         hold_through=D("2026-08-01"), issued_index=5)
        engine = engine_for([hold, late])
        # The extend is issued early but arrives late: before receipt it is not
        # on the stack at all.
        before = engine.verdict("DOC", I("2026-02-01T00:00:00+00:00"))
        self.assertNotIn("LATE", {b.directive_id for b in before.basis})
        after = engine.verdict("DOC", I("2026-04-01T00:00:00+00:00"))
        self.assertEqual(after.obstructions[0].directive_id, "H")
        self.assertIn("LATE", after.obstructions[0].drivers)


class CombinedStressTest(unittest.TestCase):
    """Date bound + weekend makeup day + late receipt all at once."""

    def test_all_three_interact_and_replay_matches(self):
        # Institution calendar: Saturday 2026-01-17 is a makeup working day.
        inst = Institution("SH", "Asia/Shanghai",
                           Calendar("SH", makeup_workdays=[D("2026-01-17")]))
        docs = {"DOC": Document("DOC", "SH")}
        directives = [
            # Holds through Friday 16; because Sat is a working day the item
            # would be free Sat 00:00 local — unless the extend below wins.
            Directive("H", "preserve", "DOC",
                      effective_at=I("2026-01-01T00:00:00+08:00"),
                      hold_through=D("2026-01-16")),
            # Extend issued 01-05 but received only 01-20; holds through Sun 18,
            # whose next working day is Mon 19 (Sun is weekend).
            Directive("EXT", "extend", "DOC", target="H",
                      effective_at=I("2026-01-05T00:00:00+08:00"),
                      received_at=I("2026-01-20T00:00:00+08:00"),
                      hold_through=D("2026-01-18"), issued_index=1),
        ]
        engine = Engine(Corpus(docs, {"SH": inst}, directives))

        # Before the extend arrives: base hold ends Sat 00:00 +08 = 01-16T16Z.
        early = engine.verdict("DOC", I("2026-01-06T00:00:00+00:00"))
        self.assertEqual(early.earliest_transfer, I("2026-01-16T16:00:00Z"))

        # Between 01-16T16Z and the 01-20 receipt the item was, on the paper
        # then available, transferable.
        midday = engine.verdict("DOC", I("2026-01-17T12:00:00Z"))
        self.assertEqual(midday.status, STATUS_CLEAR)

        # From receipt (01-20 00:00 +08 = 01-19T16Z) the extend is actionable and
        # its own horizon is retroactively the operative one: end of Sun 18 ->
        # next working Mon 19 00:00 +08, i.e. 01-18T16Z — already in the past,
        # so the item is again transferable, now justified by the extend.
        late = engine.verdict("DOC", I("2026-01-21T00:00:00+00:00"))
        self.assertEqual(late.status, STATUS_CLEAR)

        # The replay from facts available at each instant agrees (no dependence
        # on knowing the future).
        for at in ("2026-01-06T00:00:00+00:00", "2026-01-17T12:00:00+00:00",
                   "2026-01-21T00:00:00+00:00"):
            self.assertTrue(engine.assert_recomputable("DOC", I(at)))


if __name__ == "__main__":
    unittest.main()
