"""The audit trail: every counted period must be reviewable line by line."""

from __future__ import annotations

import json
import unittest

from _helpers import (
    Generation,
    LinkReport,
    Packet,
    decisions,
    merge_probe_groups,
    packets,
    single_group,
)


class AuditTrailTests(unittest.TestCase):
    def _result(self):
        # A observes 100..106, complete, settled through 104.  B observes
        # 100..103 only.  Copies: A at 100,101,102,105; B at 100,101,102,103.
        group = single_group(
            [
                LinkReport("line-A", packets(0, 1, 2, 5), live_from=100,
                           live_until=106, completeness="complete", history_cutoff=105),
                LinkReport("line-B", packets(0, 1, 2, 3), live_from=100,
                           live_until=103, completeness="complete"),
            ],
            [Generation(1, 100)],
        )
        return merge_probe_groups([group], interval=(100, 107))

    def test_every_expected_period_has_a_basis_record(self):
        result = self._result()
        gm = result.group("probe")
        self.assertEqual(set(gm.basis), set(range(100, 107)))
        for period, record in gm.basis.items():
            self.assertEqual(record["period"], period)
            self.assertIn(record["decision"], {"received", "lost", "pending"})
            self.assertTrue(record["reason"])
            for key in ("period_seq", "generation", "epoch_base", "copies",
                        "witnesses", "blocking_links", "early_ended_links",
                        "not_started_links", "truncated_links", "link_states"):
                self.assertIn(key, record)

    def test_received_record_names_wire_copies(self):
        result = self._result()
        record = result.group("probe").trace(100)
        self.assertEqual(record["decision"], "received")
        self.assertEqual(record["period_seq"], {"line-A": 0, "line-B": 0})
        self.assertEqual(len(record["copies"]), 2)
        for copy in record["copies"]:
            self.assertEqual(copy["period"], 100)
            self.assertEqual(copy["boot_epoch"], 1)

    def test_lost_record_names_witness_and_excludes_early_link(self):
        result = self._result()
        record = result.group("probe").trace(104)
        self.assertEqual(record["decision"], "lost")
        self.assertEqual(record["witnesses"], ["line-A"])
        self.assertEqual(record["early_ended_links"], ["line-B"])
        self.assertIn("line-B", record["reason"])

    def test_pending_record_names_blocking_links(self):
        result = self._result()
        record = result.group("probe").trace(106)
        self.assertEqual(record["decision"], "pending")
        self.assertIn("line-A", record["blocking_links"])

    def test_rows_match_decisions(self):
        result = self._result()
        gm = result.group("probe")
        table = decisions(gm)
        rows = {row["period"]: row for row in gm.rows()}
        self.assertEqual(set(rows), set(table))
        for period, decision in table.items():
            self.assertEqual(rows[period]["decision"], decision)

    def test_to_dict_is_json_serialisable_and_complete(self):
        result = self._result()
        payload = json.loads(json.dumps(result.to_dict()))
        self.assertEqual(payload["interval"], {"start": 100, "end": 107})
        self.assertEqual(len(payload["groups"]), 1)
        group = payload["groups"][0]
        self.assertEqual(group["name"], "probe")
        self.assertEqual(group["stats"]["expected"], 7)
        self.assertEqual(
            group["stats"]["received"]
            + group["stats"]["lost"]
            + group["stats"]["pending"],
            group["stats"]["expected"],
        )
        self.assertEqual(len(group["rows"]), 7)
        self.assertEqual(payload["totals"]["expected"], 7)

    def test_notes_explain_duplicate_records(self):
        group = single_group(
            [
                LinkReport(
                    "line-A",
                    (Packet(0, 1.0), Packet(0, 2.0)),
                    live_from=100, live_until=100, completeness="complete",
                ),
            ],
            [Generation(1, 100)],
        )
        from _helpers import MergeInputError

        # same payload twice inside one record is a data error
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(100, 101))


class TotalsTests(unittest.TestCase):
    def test_totals_sum_groups(self):
        first = single_group(
            [
                LinkReport("A", packets(0, 1, 2, 3, 6, 7, 8, 9), live_from=100,
                           live_until=109, completeness="complete"),
            ],
            [Generation(1, 100)],
            name="first",
        )
        second = single_group(
            [
                LinkReport("B", packets(0, 1, 2, 3, 4, 5, 6, 7, 8, 9), live_from=100,
                           live_until=109, completeness="complete"),
            ],
            [Generation(1, 100)],
            name="second",
        )
        result = merge_probe_groups([first, second], interval=(100, 110))
        totals = result.totals
        self.assertEqual(totals.expected, 20)
        self.assertEqual(totals.received, 18)
        self.assertEqual(totals.lost, 2)
        self.assertEqual(totals.pending, 0)
        self.assertEqual(totals.settled, 20)


if __name__ == "__main__":
    unittest.main()
