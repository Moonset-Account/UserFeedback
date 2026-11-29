"""Integration tests: interleaved streams, multi-segment backfill, persistence."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import medium_checker as mc  # noqa: E402


def build_table(blocks, patch_area=None):
    """blocks: {lba: [(pba, nblocks), ...]} -> LocationTable."""

    table = mc.LocationTable(patch_area)
    for lba, runs in blocks.items():
        segments = []
        cursor = lba
        for pba, n in runs:
            segments.append(mc.MappedSegment(cursor, pba, n))
            cursor += n
        table.map_chain(lba, segments)
    return table


def chain_of(table, lba):
    return tuple((s.lba, s.pba, s.nblocks) for s in table.chain(lba))


class InterleavedStreamTests(unittest.TestCase):
    def test_checksum_skip_checksum_ordering(self):
        table = build_table({10: [(500, 4)]})
        heads = [mc.ReadHead("h1", 5000), mc.ReadHead("h2", 5000, mc.BAND_B)]

        # 1. a complete checksum verifies the block
        first = mc.ChecksumRecord(
            10, 4, table.generation, chain_of(table, 10),
            (mc.Interval(500, 504),), ("h1",), digest="s1",
        )
        self.assertEqual(mc.apply_observation(table, first, heads).status, mc.VERIFIED)

        # 2. a forward-skip receipt through the middle downgrades it
        skip = mc.SkipReceipt(501, 503, "h1", table.generation, digest="k1")
        self.assertEqual(mc.apply_skip(table, skip, heads).affected, [10])
        self.assertEqual(table.health(10), mc.SUSPECT)

        # 3. the next pass's checksum that re-reads everything re-verifies
        table.advance_generation()
        second = mc.ChecksumRecord(
            10, 4, table.generation, chain_of(table, 10),
            (mc.Interval(500, 504),), ("h2",), digest="s2",
        )
        self.assertEqual(mc.apply_observation(table, second, heads).status, mc.VERIFIED)
        self.assertEqual(mc.needs_review(table), [])

    def test_apply_stream_records_order_and_kind(self):
        table = build_table({10: [(500, 4)], 20: [(600, 2)]})
        heads = [mc.ReadHead("h1", 5000)]
        records = [
            mc.SkipReceipt(500, 502, "h1", table.generation, digest="k"),
            mc.ChecksumRecord(
                10, 4, table.generation, chain_of(table, 10),
                (mc.Interval(500, 504),), ("h1",), digest="c-good",
            ),
            mc.ChecksumRecord(
                20, 2, table.generation, chain_of(table, 20),
                (mc.Interval(600, 601),), ("h1",), digest="c-gap",
            ),
        ]
        report = mc.apply_stream(table, records, heads)
        kinds = [(r["kind"], r["record_id"], r["status"]) for r in report["records"]]
        self.assertEqual(
            kinds,
            [
                ("skip", "k", "applied"),
                ("checksum", "c-good", "refused"),  # contradicted by the skip
                ("checksum", "c-gap", "suspect"),
            ],
        )
        self.assertEqual([r["lba"] for r in report["needs_review"]], [10, 20])
        json.dumps(report)

    def test_two_blocks_do_not_leak_health(self):
        table = build_table({10: [(500, 2)], 11: [(600, 2)]})
        heads = [mc.ReadHead("h1", 5000)]
        good = mc.ChecksumRecord(
            10, 2, table.generation, chain_of(table, 10),
            (mc.Interval(500, 502),), ("h1",), digest="b10",
        )
        bad = mc.ChecksumRecord(
            11, 2, table.generation, chain_of(table, 11),
            (mc.Interval(600, 601),), ("h1",), digest="b11",
        )
        mc.apply_observation(table, good, heads)
        mc.apply_observation(table, bad, heads)
        self.assertEqual(table.health(10), mc.VERIFIED)
        self.assertEqual(table.health(11), mc.SUSPECT)
        self.assertEqual([r["lba"] for r in mc.needs_review(table)], [11])


class MultiSegmentBackfillTests(unittest.TestCase):
    def setUp(self):
        self.table = build_table(
            {100: [(1000, 2), (2000, 2), (3000, 2)]},
            patch_area=mc.PatchArea([(9000, 9004), (9500, 9502)], slot_size=1),
        )
        self.area = self.table.patch_area
        # Read lba 100, 102 and 105; the unread lbas are {101} and {103, 104},
        # i.e. two gaps that land in two different physical segments.
        self.record = mc.ChecksumRecord(
            100, 6, self.table.generation, chain_of(self.table, 100),
            (mc.Interval(1000, 1001), mc.Interval(2000, 2001), mc.Interval(3001, 3002)),
            ("h1",), digest="big-backfill",
        )

    def test_one_record_fills_gaps_in_two_segments(self):
        result = mc.apply_backfill(
            self.table, self.area, self.record, gaps=[(101, 1), (103, 2)]
        )
        self.assertEqual(result.status, "applied")
        self.assertEqual(
            [(p["lba"], p["nblocks"], p["pba"]) for p in result.patched],
            [(101, 1, 9000), (103, 2, 9001)],
        )
        self.assertEqual(result.allocated, 2)
        self.assertEqual(self.area.free_blocks(), 3)
        chain = self.table.chain(100)
        self.assertEqual(
            [(s.lba, s.pba, s.nblocks) for s in chain],
            [(100, 1000, 1), (101, 9000, 1), (102, 2000, 1), (103, 9001, 2), (105, 3001, 1)],
        )
        self.assertEqual(
            [s.patched_by for s in chain], [None, 0, None, 1, None]
        )

    def test_adjacent_gaps_merge_into_one_patch_run(self):
        # Reading only lba 100 and 105 leaves lba 101..104 unread: adjacent in
        # LBA space even though they live in two physical segments, so they
        # must be one contiguous allocation, not two.
        record = mc.ChecksumRecord(
            100, 6, self.table.generation, chain_of(self.table, 100),
            (mc.Interval(1000, 1001), mc.Interval(3001, 3002)),
            ("h1",), digest="adjacent-gaps",
        )
        result = mc.apply_backfill(self.table, self.area, record)
        self.assertEqual(result.patched, [{
            "lba": 101, "nblocks": 4, "pba": 9000, "slot_id": 0,
            "source": "adjacent-gaps",
        }])
        self.assertEqual(self.table.patch_source(0), "adjacent-gaps")

    def test_second_record_keeps_first_provenance(self):
        mc.apply_backfill(
            self.table, self.area, self.record, gaps=[(101, 1), (103, 2)]
        )
        follow = mc.ChecksumRecord(
            100, 6, self.table.generation, chain_of(self.table, 100),
            (mc.Interval(1000, 1006),), ("h1",), digest="big-backfill-2",
        )
        result = mc.apply_backfill(
            self.table, self.area, follow, gaps=[(101, 1), (103, 2), (105, 1)]
        )
        self.assertEqual(
            [(k["lba"], k["source"]) for k in result.kept],
            [(101, "big-backfill"), (103, "big-backfill")],
        )
        self.assertEqual(
            [(p["lba"], p["source"]) for p in result.patched],
            [(105, "big-backfill-2")],
        )
        self.assertEqual(result.allocated, 1)
        self.assertEqual(self.table.patch_source(0), "big-backfill")
        self.assertEqual(self.table.patch_source(1), "big-backfill")
        self.assertEqual(self.table.patch_source(2), "big-backfill-2")

    def test_backfill_then_stale_record_refused(self):
        mc.apply_backfill(
            self.table, self.area, self.record, gaps=[(101, 1), (103, 2)]
        )
        stale = mc.ChecksumRecord(
            100, 6, self.record.generation, chain_of(self.table, 100),
            (mc.Interval(1000, 1006),), ("h1",), digest="stale-after-backfill",
        )
        result = mc.apply_observation(self.table, stale, [mc.ReadHead("h1", 9000)])
        self.assertEqual(result.status, "refused")
        self.assertEqual(result.reason, "chain_stale")

    def test_state_round_trip_after_multi_segment_backfill(self):
        mc.apply_backfill(
            self.table, self.area, self.record, gaps=[(101, 1), (103, 2)]
        )
        blob = json.loads(json.dumps(self.table.to_dict()))
        restored = mc.LocationTable.from_dict(blob)
        self.assertEqual(restored.to_dict(), self.table.to_dict())
        self.assertEqual(restored.patch_source(0), "big-backfill")
        self.assertEqual(restored.patch_source(1), "big-backfill")
        self.assertEqual(restored.patch_area.free_blocks(), 3)


class PersistenceTests(unittest.TestCase):
    def test_round_trip_keeps_health_and_review(self):
        table = build_table({7: [(700, 3)]})
        heads = [mc.ReadHead("h1", 9000)]
        rec = mc.ChecksumRecord(
            7, 3, table.generation, chain_of(table, 7),
            (mc.Interval(700, 701),), ("h1",), digest="p1",
        )
        mc.apply_observation(table, rec, heads)
        blob = json.loads(json.dumps(table.to_dict()))
        restored = mc.LocationTable.from_dict(blob)
        self.assertEqual(restored.health(7), mc.SUSPECT)
        self.assertEqual(restored.defect_windows(7), [mc.Interval(701, 703)])
        self.assertEqual(mc.needs_review(restored), mc.needs_review(table))

    def test_invalid_state_is_rejected(self):
        with self.assertRaises(ValueError):
            mc.LocationTable.from_dict({"schema": 99})
        with self.assertRaises(ValueError):
            mc.LocationTable.from_dict(
                {
                    "chains": {"1": [{"lba": 1, "pba": 5, "nblocks": 0}]},
                }
            )


if __name__ == "__main__":
    unittest.main()
