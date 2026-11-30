"""Input validation and diagnostic codes.

Malformed evidence must fail loudly and with a stable code rather than produce a
plausible-looking wrong deadline.  These tests pin the failure modes.
"""

from __future__ import annotations

import unittest
from datetime import datetime

import support
from support import D, I

from preservation import (
    Calendar,
    Corpus,
    DataError,
    Directive,
    Document,
    Engine,
    InputError,
    Institution,
    NaiveTimestampError,
    UnknownTimezoneError,
    parse_instant,
)


def base():
    inst = Institution("SH", "Asia/Shanghai", Calendar("SH"))
    docs = {"ORIG": Document("ORIG", "SH")}
    return docs, {"SH": inst}


class DirectiveValidationTest(unittest.TestCase):
    def test_unknown_kind_rejected(self):
        with self.assertRaises(DataError) as ctx:
            Directive("D", "suspend", "ORIG", effective_at=I("2026-01-01T00:00:00Z"))
        self.assertEqual(ctx.exception.code, "bad_kind")

    def test_release_requires_target(self):
        with self.assertRaises(DataError) as ctx:
            Directive("R", "release", "ORIG", effective_at=I("2026-01-01T00:00:00Z"))
        self.assertEqual(ctx.exception.code, "missing_target")

    def test_release_cannot_carry_bounds(self):
        with self.assertRaises(DataError) as ctx:
            Directive("R", "release", "ORIG", target="H",
                      effective_at=I("2026-01-01T00:00:00Z"), hold_through=D("2026-02-01"))
        self.assertEqual(ctx.exception.code, "release_has_hold")

    def test_naive_effective_rejected(self):
        with self.assertRaises(NaiveTimestampError):
            Directive("H", "preserve", "ORIG", effective_at=datetime(2026, 1, 1))

    def test_naive_parse_rejected(self):
        with self.assertRaises(NaiveTimestampError):
            parse_instant("2026-01-01T00:00:00", "x")

    def test_unknown_timezone_rejected(self):
        with self.assertRaises(UnknownTimezoneError):
            Institution("X", "Mars/Olympus", Calendar("X"))

    def test_expiry_before_effective_rejected(self):
        docs, insts = base()
        directives = [
            Directive("H", "preserve", "ORIG",
                      effective_at=I("2026-03-01T00:00:00+08:00"),
                      expiry_at=I("2026-02-01T00:00:00+08:00")),
        ]
        with self.assertRaises(DataError) as ctx:
            Corpus(docs, insts, directives)
        self.assertEqual(ctx.exception.code, "expiry_before_effective")


class CorpusValidationTest(unittest.TestCase):
    def test_unknown_parent(self):
        inst = Institution("SH", "Asia/Shanghai", Calendar("SH"))
        docs = {"C": Document("C", "SH", copied_from="ghost",
                              copy_established_at=I("2026-01-01T00:00:00Z"))}
        with self.assertRaises(DataError) as ctx:
            Corpus(docs, {"SH": inst}, [])
        self.assertEqual(ctx.exception.code, "unknown_parent")

    def test_lineage_cycle(self):
        inst = Institution("SH", "Asia/Shanghai", Calendar("SH"))
        docs = {
            "A": Document("A", "SH", copied_from="B",
                          copy_established_at=I("2026-01-02T00:00:00Z")),
            "B": Document("B", "SH", copied_from="A",
                          copy_established_at=I("2026-01-01T00:00:00Z")),
        }
        with self.assertRaises(DataError) as ctx:
            Corpus(docs, {"SH": inst}, [])
        self.assertEqual(ctx.exception.code, "lineage_cycle")

    def test_copy_without_establishment_time(self):
        inst = Institution("SH", "Asia/Shanghai", Calendar("SH"))
        with self.assertRaises(DataError) as ctx:
            Document("C", "SH", copied_from="A")
        self.assertEqual(ctx.exception.code, "missing_copy_time")

    def test_copy_before_parent(self):
        inst = Institution("SH", "Asia/Shanghai", Calendar("SH"))
        docs = {
            "BASE": Document("BASE", "SH"),
            "PARENT": Document("PARENT", "SH", copied_from="BASE",
                               copy_established_at=I("2026-01-20T00:00:00Z")),
            "CHILD": Document("CHILD", "SH", copied_from="PARENT",
                              copy_established_at=I("2026-01-10T00:00:00Z")),
        }
        with self.assertRaises(DataError) as ctx:
            Corpus(docs, {"SH": inst}, [])
        self.assertEqual(ctx.exception.code, "copy_before_parent")

    def test_override_on_non_copy_rejected(self):
        docs, insts = base()
        directives = [
            Directive("H", "preserve", "ORIG",
                      effective_at=I("2026-01-01T00:00:00Z")),
            Directive("O", "extend", "ORIG", accessor="ORIG", target="H",
                      effective_at=I("2026-01-02T00:00:00Z")),
        ]
        with self.assertRaises(DataError) as ctx:
            Corpus(docs, insts, directives)
        self.assertEqual(ctx.exception.code, "accessor_not_copy")

    def test_target_cycle_rejected_by_engine(self):
        docs, insts = base()
        directives = [
            Directive("H", "preserve", "ORIG", effective_at=I("2026-01-01T00:00:00Z")),
            Directive("R1", "release", "ORIG", target="R2",
                      effective_at=I("2026-01-02T00:00:00Z")),
            Directive("R2", "release", "ORIG", target="R1",
                      effective_at=I("2026-01-03T00:00:00Z")),
        ]
        with self.assertRaises(DataError) as ctx:
            Engine(Corpus(docs, insts, directives, strict=False))
        self.assertEqual(ctx.exception.code, "target_cycle")

    def test_unknown_item_at_query(self):
        docs, insts = base()
        engine = Engine(Corpus(docs, insts, []))
        with self.assertRaises(InputError) as ctx:
            engine.verdict("nope", I("2026-01-01T00:00:00Z"))
        self.assertEqual(ctx.exception.code, "unknown_item")


if __name__ == "__main__":
    unittest.main()
