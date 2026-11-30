"""Copy-lineage inheritance and override rules.

Specified behaviour under test:

* a copy inherits the directives that bound its original **at establishment**;
* later revisions of the original do *not* reach the copy;
* a revision explicitly designated ``accessor == <copy>`` reaches only that
  copy (and any further copy that existed at the right time), never the
  original or a sibling.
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


def corpus(directives):
    sh = Institution("SH", "Asia/Shanghai", Calendar("SH"))
    ny = Institution("NY", "America/New_York", Calendar("NY"))
    docs = {
        "ORIG": Document("ORIG", "SH"),
        # copy made while `H1` was the live hold
        "COPY": Document("COPY", "NY", copied_from="ORIG",
                         copy_established_at=I("2026-01-10T00:00:00+08:00")),
        # sibling copy made after `H2` superseded `H1`
        "SIB": Document("SIB", "NY", copied_from="ORIG",
                        copy_established_at=I("2026-03-15T00:00:00+08:00")),
    }
    return Corpus(docs, {"SH": sh, "NY": ny}, directives)


BASE = [
    Directive("H1", "preserve", "ORIG",
              effective_at=I("2026-01-01T00:00:00+08:00"),
              hold_through=D("2026-02-01"), issued_index=0),
    Directive("H2", "preserve", "ORIG",
              effective_at=I("2026-03-01T00:00:00+08:00"),
              hold_through=D("2026-06-01"), issued_index=1),
]


class InheritanceTest(unittest.TestCase):
    def test_snapshot_frozen_at_establishment(self):
        engine = Engine(corpus(BASE))
        # COPY was made on 2026-01-10, when only H1 bound ORIG (H2 not yet
        # effective).  It must carry H1 and never pick up H2.
        mid = engine.verdict("COPY", I("2026-05-01T00:00:00+00:00"))
        self.assertEqual(mid.status, STATUS_CLEAR)
        inherited = [b for b in mid.basis if b.origin == "inherited"]
        self.assertEqual({b.directive_id for b in inherited}, {"H1"})

        # While H1 still runs, the copy is held by its inherited snapshot.
        early = engine.verdict("COPY", I("2026-01-20T00:00:00+00:00"))
        self.assertEqual(early.status, STATUS_PRESERVED)
        self.assertEqual(early.obstructions[0].directive_id, "H1")

    def test_later_revision_does_not_propagate(self):
        engine = Engine(corpus(BASE))
        orig = engine.verdict("ORIG", I("2026-05-01T00:00:00+00:00"))
        copy = engine.verdict("COPY", I("2026-05-01T00:00:00+00:00"))
        self.assertEqual(orig.status, STATUS_PRESERVED)
        self.assertEqual(orig.obstructions[0].directive_id, "H2")
        self.assertEqual(copy.status, STATUS_CLEAR)

    def test_sibling_takes_the_snapshot_that_existed_for_it(self):
        engine = Engine(corpus(BASE))
        sib = engine.verdict("SIB", I("2026-05-01T00:00:00+00:00"))
        self.assertEqual(sib.status, STATUS_PRESERVED)
        self.assertEqual(sib.obstructions[0].directive_id, "H2")

    def test_override_binds_only_designated_copy(self):
        override = Directive(
            "OVR", "release", "ORIG", accessor="COPY", target="H1",
            effective_at=I("2026-01-20T00:00:00+08:00"),
        )
        engine = Engine(corpus(BASE + [override]))
        obs = I("2026-01-25T00:00:00+00:00")
        # The original and the sibling are untouched by an override of COPY.
        self.assertEqual(engine.verdict("ORIG", obs).status, STATUS_PRESERVED)
        # The designated copy records the release as an override on its stack.
        copy = engine.verdict("COPY", obs)
        origins = {(b.directive_id, b.origin) for b in copy.basis}
        self.assertIn(("OVR", "override"), origins)
        self.assertIn(("H1", "inherited"), origins)

    def test_override_can_extend_the_copy_beyond_snapshot(self):
        override = Directive(
            "OVR", "extend", "ORIG", accessor="COPY", target="H1",
            effective_at=I("2026-01-15T00:00:00+08:00"),
            hold_through=D("2026-05-01"),
        )
        engine = Engine(corpus(BASE + [override]))
        # COPY's inherited H1 would end 2026-02-02 local; the override renews
        # it for this copy only.
        obs = I("2026-03-01T00:00:00+00:00")
        copy = engine.verdict("COPY", obs)
        self.assertEqual(copy.status, STATUS_PRESERVED)
        self.assertIn("OVR", copy.obstructions[0].drivers)

    def test_override_release_targets_the_copys_inherited_hold(self):
        # A release written on the original but addressed to the copy must
        # suspend the *inherited* hold on that copy only — not the original,
        # and not a sibling.
        sh = Institution("SH", "Asia/Shanghai", Calendar("SH"))
        docs = {
            "O": Document("O", "SH"),
            "C": Document("C", "SH", copied_from="O",
                          copy_established_at=I("2026-01-05T00:00:00+08:00")),
            "S": Document("S", "SH", copied_from="O",
                          copy_established_at=I("2026-01-06T00:00:00+08:00")),
        }
        directives = [
            Directive("H", "preserve", "O",
                      effective_at=I("2026-01-01T00:00:00+08:00"), hold_through=D("2026-02-01")),
            Directive("REL-C", "release", "O", accessor="C", target="H",
                      effective_at=I("2026-01-10T00:00:00+08:00")),
        ]
        engine = Engine(Corpus(docs, {"SH": sh}, directives))
        obs = I("2026-01-20T00:00:00+00:00")
        self.assertEqual(engine.verdict("O", obs).status, STATUS_PRESERVED)
        self.assertEqual(engine.verdict("S", obs).status, STATUS_PRESERVED)
        copy = engine.verdict("C", obs)
        self.assertEqual(copy.status, STATUS_CLEAR)
        kinds = {(b.directive_id, b.origin, b.verdict) for b in copy.basis}
        self.assertIn(("H", "inherited", "suspended"), kinds)
        self.assertIn(("REL-C", "override", "binding"), kinds)

    def test_three_level_chain(self):
        sh = Institution("SH", "Asia/Shanghai", Calendar("SH"))
        docs = {
            "A": Document("A", "SH"),
            "B": Document("B", "SH", copied_from="A",
                          copy_established_at=I("2026-01-05T00:00:00+08:00")),
            "C": Document("C", "SH", copied_from="B",
                          copy_established_at=I("2026-02-15T00:00:00+08:00")),
        }
        directives = [
            Directive("HA", "preserve", "A",
                      effective_at=I("2026-01-01T00:00:00+08:00"),
                      hold_through=D("2026-03-01")),
        ]
        engine = Engine(Corpus(docs, {"SH": sh}, directives))
        c = engine.verdict("C", I("2026-02-20T00:00:00+00:00"))
        self.assertEqual(c.status, STATUS_PRESERVED)
        chain = {b.directive_id for b in c.basis if b.origin == "inherited"}
        self.assertEqual(chain, {"HA"})
        # And it ends when the shared hold ends.
        self.assertEqual(
            engine.verdict("C", I("2026-03-05T00:00:00+00:00")).status, STATUS_CLEAR
        )


if __name__ == "__main__":
    unittest.main()
