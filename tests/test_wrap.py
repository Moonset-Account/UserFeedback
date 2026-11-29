"""Counter wrap-around: watermarks explain wrapped wire values."""

from __future__ import annotations

import unittest

from _helpers import (
    MODULUS,
    Generation,
    LinkReport,
    MergeInputError,
    Packet,
    decisions,
    merge_probe_groups,
    resolve_period,
    single_group,
)


class ResolvePeriodTests(unittest.TestCase):
    def test_base_case(self):
        self.assertEqual(resolve_period(3, 100), 103)

    def test_full_lap(self):
        self.assertEqual(resolve_period(3, 100, lap=1), 100 + MODULUS + 3)

    def test_rejects_negative_lap(self):
        with self.assertRaises(MergeInputError):
            resolve_period(3, 100, lap=-1)

    def test_rejects_out_of_range_wire_value(self):
        with self.assertRaises(MergeInputError):
            resolve_period(MODULUS, 100)


class WrapTests(unittest.TestCase):
    def _wrapped_group(self):
        # watermark 0: counter reads 0 at period 0.  Window straddles the wrap.
        seqs = [MODULUS - 3, MODULUS - 2, MODULUS - 1, 0, 1, 2, 3, 4]
        return single_group(
            [
                LinkReport(
                    "A",
                    tuple(Packet(s, float(i)) for i, s in enumerate(seqs)),
                    live_from=MODULUS - 3,
                    live_until=MODULUS + 4,
                    completeness="complete",
                ),
            ],
            [Generation(1, 0)],
        )

    def test_low_seq_after_wrap_maps_high(self):
        group = self._wrapped_group()
        result = merge_probe_groups([group], interval=(MODULUS - 3, MODULUS + 5))
        table = decisions(result.group("probe"))
        self.assertEqual(set(table), set(range(MODULUS - 3, MODULUS + 5)))
        self.assertEqual(set(table.values()), {"received"})
        # period 0 after the wrap has lap 1
        wrap_record = result.group("probe").trace(MODULUS)
        self.assertEqual(wrap_record["copies"][0]["period_seq"], 0)
        self.assertEqual(wrap_record["copies"][0]["lap"], 1)

    def test_wrap_plus_duplicate_delivery_counts_once(self):
        seqs = [MODULUS - 2, MODULUS - 1, 0, 1, 2, 3, 4, 5]
        interval = (MODULUS - 2, MODULUS + 6)
        group = single_group(
            [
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
            ],
            [Generation(1, 0)],
        )
        result = merge_probe_groups([group], interval=interval)
        stats = result.group("probe").stats
        self.assertEqual(stats.expected, 8)
        self.assertEqual(stats.received, 8)
        self.assertEqual(stats.lost, 0)

    def test_interval_longer_than_one_lap_rejected(self):
        group = single_group(
            [
                LinkReport("A", (Packet(0, 0.0),), live_from=0, live_until=0),
            ],
            [Generation(1, 0)],
        )
        with self.assertRaises(MergeInputError):
            merge_probe_groups([group], interval=(0, MODULUS + 1))


if __name__ == "__main__":
    unittest.main()
