"""Counter wrap and a domain switch happening at the same time."""

from __future__ import annotations

import unittest

from _helpers import (
    MODULUS,
    Generation,
    LinkReport,
    Packet,
    decisions,
    merge_probe_groups,
    single_group,
)


def _build(watermark, extra_downtime=0):
    interval = (watermark + MODULUS - 2, watermark + MODULUS + 6)
    seqs = [(period - watermark) % MODULUS for period in range(*interval)]
    assert seqs == [MODULUS - 2, MODULUS - 1, 0, 1, 2, 3, 4, 5]
    generations = [Generation(1, 0), Generation(2, watermark, watermark - 50)]
    links = [
        LinkReport(
            "line-A",
            tuple(Packet(s, float(i)) for i, s in enumerate(seqs[:6])),
            live_from=interval[0], live_until=interval[1] - 1,
            completeness="complete",
        ),
        LinkReport(
            "line-B",
            tuple(Packet(s, float(i) + 0.5) for i, s in enumerate(seqs)),
            live_from=interval[0], live_until=interval[1] - 1,
            completeness="complete",
        ),
    ]
    return interval, generations, links, seqs


class WrapSwitchTests(unittest.TestCase):
    def test_duplicates_across_wrap_count_once(self):
        interval, generations, links, seqs = _build(100)
        group = single_group(links, generations)
        result = merge_probe_groups([group], interval=interval)
        gm = result.group("probe")
        self.assertEqual(gm.stats.expected, 8)
        self.assertEqual(gm.stats.received, 8)
        self.assertEqual(gm.stats.lost, 0)
        self.assertEqual(gm.stats.pending, 0)
        # the low seqs after the wrap belong to the high logical periods
        table = decisions(gm)
        self.assertEqual(set(table.values()), {"received"})

    def test_audit_records_lap_and_generation(self):
        interval, generations, links, seqs = _build(100)
        group = single_group(links, generations)
        result = merge_probe_groups([group], interval=interval)
        gm = result.group("probe")
        # period at interval[0] + 2 is the first after the wrap
        record = gm.trace(interval[0] + 2)
        self.assertEqual(record["generation"], 2)
        self.assertEqual(record["epoch_base"], 100)
        self.assertEqual(len(record["copies"]), 2)  # duplicate delivery
        for copy in record["copies"]:
            self.assertEqual(copy["period_seq"], 0)
            self.assertEqual(copy["lap"], 1)
            self.assertEqual(copy["epoch_base"], 100)

    def test_each_period_has_one_auditable_row(self):
        interval, generations, links, seqs = _build(100)
        group = single_group(links, generations)
        result = merge_probe_groups([group], interval=interval)
        gm = result.group("probe")
        rows = gm.rows()
        self.assertEqual([row["period"] for row in rows], list(range(*interval)))
        for index, row in enumerate(rows):
            self.assertEqual(row["decision"], "received")
            if index < 6:  # line-A delivered the first six periods on both links
                self.assertEqual(row["copies"], 2)
                self.assertEqual(row["links_with_copy"], ["line-A", "line-B"])
            else:
                self.assertEqual(row["copies"], 1)
                self.assertEqual(row["links_with_copy"], ["line-B"])


if __name__ == "__main__":
    unittest.main()
