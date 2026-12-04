"""Tests for the input model, validation, transfer table and dict loader."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import routepublish as rp  # noqa: E402
from routepublish import RouteDataError, TransferTable  # noqa: E402


class TransferTableTests(unittest.TestCase):
    def test_directed_lookup_and_same_line_zero(self):
        table = TransferTable([("A", "B", 5), ("B", "A", 2)])
        self.assertEqual(table.minutes("A", "B"), 5)
        self.assertEqual(table.minutes("B", "A"), 2)
        self.assertEqual(table.minutes("A", "A"), 0)
        self.assertEqual(table.minutes(None, "A"), 0)
        self.assertEqual(table.minutes("A", None), 0)

    def test_missing_pair_uses_default(self):
        table = TransferTable(default_minutes=7)
        self.assertEqual(table.minutes("A", "C"), 7)

    def test_symmetric_fallback(self):
        table = TransferTable([("A", "B", 4)], symmetric=True)
        self.assertEqual(table.minutes("B", "A"), 4)
        table2 = TransferTable([("A", "B", 4)], symmetric=False)
        self.assertEqual(table2.minutes("B", "A"), 0)

    def test_negative_rejected(self):
        with self.assertRaises(ValueError):
            TransferTable([("A", "B", -1)])

    def test_from_dict_key_forms(self):
        table = TransferTable.from_dict({"L1->L2": 3, "L2|L1": 6})
        self.assertEqual(table.minutes("L1", "L2"), 3)
        self.assertEqual(table.minutes("L2", "L1"), 6)
        with self.assertRaises(ValueError):
            TransferTable.from_dict({"garbage": 1})

    def test_as_dict_sorted(self):
        table = TransferTable([("B", "A", 1), ("A", "B", 2)])
        self.assertEqual(table.as_dict(), {"A->B": 2.0, "B->A": 1.0})


class ModelValidationTests(unittest.TestCase):
    def test_stop_requires_id_and_name(self):
        with self.assertRaises(RouteDataError):
            rp.Stop(id="", name="x")
        with self.assertRaises(RouteDataError):
            rp.Stop(id="P", name="")

    def test_segment_negative_minutes_rejected(self):
        with self.assertRaises(RouteDataError):
            rp.Segment(id="e", line_id="L", from_stop="A", to_stop="B", minutes=-1)

    def test_unknown_references_collected(self):
        b = rp.NetworkBuilder()
        b.add_stop("A", "甲")
        b.add_line("L1")
        b.add_segment("e1", "NO_LINE", "A", "GHOST", 1)
        with self.assertRaises(RouteDataError) as ctx:
            b.build()
        problems = " ".join(ctx.exception.problems)
        self.assertIn("unknown line", problems)
        self.assertIn("GHOST", problems)

    def test_duplicate_ids_rejected(self):
        b = rp.NetworkBuilder()
        b.add_stop("A", "甲")
        b.add_stop("A", "重复")
        with self.assertRaises(RouteDataError):
            b.build()

    def test_segment_without_tickets_defaults_to_all_classes(self):
        b = rp.NetworkBuilder()
        b.add_stop("A", "甲").add_stop("B", "乙")
        b.add_line("L")
        b.set_ticket_classes(["S", "V"])
        b.add_segment("e", "L", "A", "B", 2)  # no ticket restriction
        net = b.build()
        self.assertEqual(net.segments[0].ticket_classes, frozenset({"S", "V"}))
        self.assertEqual(net.ticket_classes, ["S", "V"])

    def test_undeclared_ticket_class_rejected(self):
        b = rp.NetworkBuilder()
        b.add_stop("A", "甲").add_stop("B", "乙")
        b.add_line("L")
        b.set_ticket_classes(["S"])
        b.add_segment("e", "L", "A", "B", 2, ["S", "GHOST"])
        with self.assertRaises(RouteDataError):
            b.build()

    def test_permission_unknown_refs_rejected(self):
        b = rp.NetworkBuilder()
        b.add_stop("A", "甲")
        b.set_permission("GHOST", "L")
        with self.assertRaises(RouteDataError):
            b.build()


class DictLoaderTests(unittest.TestCase):
    def test_campus_dict_loads_and_indexes(self):
        net = rp.RouteNetwork.from_dict(rp.synthetic.campus_network_dict())
        self.assertEqual({s.id for s in net.public_stops()}, {"PG", "PM"})
        self.assertEqual({s.id for s in net.internal_stops()}, {"IX"})
        self.assertEqual(net.transfer.minutes("A", "B"), 5)
        self.assertTrue(net.board_allowed("A", "PM"))
        # Default permission for an unlisted line/stop is open.
        self.assertTrue(net.alight_allowed("B", "PG"))
        self.assertEqual(net.stop_name("IX"), "秘密车库")

    def test_builder_chaining_and_names(self):
        b = rp.NetworkBuilder()
        net = (
            b.add_stop("P1", "一号门")
            .add_internal_stop("I1", "库区")
            .add_line("L1", "接驳线")
            .add_segment("E1", "L1", "P1", "I1", 3, ["T"])
            .set_ticket_classes(["T"])
            .build()
        )
        self.assertEqual(net.line_name("L1"), "接驳线")
        self.assertEqual(net.lines["L1"].display_name, "接驳线")
        self.assertEqual(net.segments_at("L1", "P1")[0].id, "E1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
