"""Unit tests for the offline location-table update module.

Run with::

    python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import medium_checker as mc  # noqa: E402


def two_segment_block(lba=100, a=(1000, 3), b=(1003, 3)):
    return [
        mc.MappedSegment(lba=lba, pba=a[0], nblocks=a[1]),
        mc.MappedSegment(lba=lba + a[1], pba=b[0], nblocks=b[1]),
    ]


def full_chain(lba, segments):
    return tuple((s.lba, s.pba, s.nblocks) for s in segments)


class IntervalTests(unittest.TestCase):
    def test_rejects_reversed_interval(self):
        with self.assertRaises(ValueError):
            mc.Interval(10, 9)

    def test_zero_length_is_allowed_and_empty(self):
        self.assertEqual(len(mc.Interval(7, 7)), 0)
        self.assertFalse(mc.Interval(7, 7).contains(7))

    def test_merge_and_intersection(self):
        merged = mc.merge_intervals(
            [mc.Interval(5, 8), mc.Interval(1, 3), mc.Interval(2, 6)]
        )
        self.assertEqual([iv.to_tuple() for iv in merged], [(1, 8)])
        self.assertEqual(
            mc.Interval(4, 10).intersection(mc.Interval(8, 12)).to_tuple(), (8, 10)
        )
        self.assertIsNone(mc.Interval(1, 2).intersection(mc.Interval(2, 3)))

    def test_bool_is_not_an_int(self):
        with self.assertRaises(TypeError):
            mc.Interval(True, 4)


class ChainTests(unittest.TestCase):
    def test_map_chain_requires_contiguous_tiling(self):
        table = mc.LocationTable()
        with self.assertRaises(ValueError):
            table.map_chain(
                100,
                [
                    mc.MappedSegment(100, 1000, 3),
                    mc.MappedSegment(104, 1003, 3),
                ],
            )
        self.assertEqual(table.lbas(), [])

    def test_identical_remap_is_a_noop(self):
        table = mc.LocationTable()
        gen = table.map_chain(100, two_segment_block())
        again = table.map_chain(100, two_segment_block())
        self.assertEqual(gen, again)
        self.assertEqual(table.chain_generation(100), gen)

    def test_moved_mapping_downgrades_health(self):
        table = mc.LocationTable()
        table.map_chain(100, two_segment_block())
        heads = [mc.ReadHead("h", 10_000)]
        rec = mc.ChecksumRecord(
            100, 6, table.chain_generation(100), full_chain(100, table.chain(100)),
            (mc.Interval(1000, 1003), mc.Interval(1003, 1006)), ("h",), digest="v1",
        )
        self.assertEqual(mc.apply_observation(table, rec, heads).status, mc.VERIFIED)
        self.assertEqual(table.health(100), mc.VERIFIED)

        table.map_chain(100, two_segment_block(b=(1010, 3)))
        self.assertEqual(table.health(100), mc.SUSPECT)
        review = mc.needs_review(table)
        self.assertEqual([row["lba"] for row in review], [100])
        self.assertIn("mapping_changed_since_verification", review[0]["reasons"])


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.table = mc.LocationTable()
        self.table.map_chain(100, two_segment_block())
        self.gen = self.table.chain_generation(100)
        self.heads = [mc.ReadHead("head-a", frontier=2000)]

    def record(self, **kwargs):
        defaults = dict(
            lba=100,
            nblocks=6,
            generation=self.gen,
            chain=((100, 1000, 3), (103, 1003, 3)),
            read_sectors=(mc.Interval(1000, 1003), mc.Interval(1003, 1006)),
            heads=("head-a",),
            digest="rec",
        )
        defaults.update(kwargs)
        return mc.ChecksumRecord(**defaults)

    def test_full_read_verifies(self):
        result = mc.apply_observation(self.table, self.record(), self.heads)
        self.assertEqual(result.status, mc.VERIFIED)
        self.assertEqual(result.defect_windows, [])
        self.assertEqual(self.table.health(100), mc.VERIFIED)
        self.assertEqual(mc.needs_review(self.table), [])

    def test_forward_jump_leaves_block_suspect(self):
        rec = self.record(read_sectors=(mc.Interval(1000, 1003), mc.Interval(1005, 1006)))
        result = mc.apply_observation(self.table, rec, self.heads)
        self.assertEqual(result.status, mc.SUSPECT)
        self.assertEqual(result.reason, "incomplete_read")
        self.assertEqual(result.defect_windows, [{"pba": 1003, "nblocks": 2}])
        review = mc.needs_review(self.table)
        self.assertEqual(review[0]["defect_windows"], [{"pba": 1003, "nblocks": 2}])

    def test_read_outside_chain_is_refused(self):
        rec = self.record(
            read_sectors=(mc.Interval(1000, 1003), mc.Interval(1003, 1007))
        )
        result = mc.apply_observation(self.table, rec, self.heads)
        self.assertEqual(result.status, "refused")
        self.assertEqual(result.reason, "read_outside_chain")
        self.assertEqual(self.table.health(100), mc.SUSPECT)

    def test_read_past_head_frontier_is_refused(self):
        heads = [mc.ReadHead("head-a", frontier=1004)]
        result = mc.apply_observation(self.table, self.record(), heads)
        self.assertEqual(result.status, "refused")
        self.assertEqual(result.reason, "outside_scan_boundary")

    def test_unknown_head_raises(self):
        with self.assertRaises(ValueError):
            mc.apply_observation(self.table, self.record(), [])

    def test_late_record_does_not_update_health(self):
        fresh = self.record(
            read_sectors=(mc.Interval(1000, 1003), mc.Interval(1005, 1006)),
            digest="fresh",
        )
        mc.apply_observation(self.table, fresh, self.heads)
        self.assertEqual(self.table.health(100), mc.SUSPECT)

        late = self.record(digest="late", generation=self.gen - 1 + 0)
        # same generation as the chain, but older than the applied observation
        late = self.record(digest="late", generation=self.gen)
        # force it to look older than the last observation recorded
        self.table._last_observation[100] = self.gen + 1
        result = mc.apply_observation(self.table, late, self.heads)
        self.assertEqual(result.status, "superseded")
        self.assertEqual(self.table.health(100), mc.SUSPECT)

    def test_stale_chain_generation_is_refused(self):
        self.table.map_chain(100, two_segment_block(b=(1010, 3)))
        result = mc.apply_observation(self.table, self.record(), self.heads)
        self.assertEqual(result.status, "refused")
        self.assertEqual(result.reason, "chain_stale")
        self.assertEqual(self.table.health(100), mc.SUSPECT)

    def test_chain_mismatch_is_refused(self):
        # A chain that differs at the same generation can only arise from a
        # restored state whose last observation is equally current.
        table = mc.LocationTable()
        table.map_chain(100, two_segment_block())
        state = table.to_dict()
        state["chains"]["100"][1] = {
            "lba": 103, "pba": 1004, "nblocks": 3, "patched_by": None,
        }
        table = mc.LocationTable.from_dict(state)
        rec = mc.ChecksumRecord(
            100, 6, table.chain_generation(100), ((100, 1000, 3), (103, 1003, 3)),
            (mc.Interval(1000, 1006),), ("head-a",), digest="mismatch",
        )
        result = mc.apply_observation(table, rec, [mc.ReadHead("head-a", 2000)])
        self.assertEqual(result.status, "refused")
        self.assertEqual(result.reason, "chain_mismatch")

    def test_duplicate_record_proves_once(self):
        rec = self.record()
        first = mc.apply_observation(self.table, rec, self.heads)
        second = mc.apply_observation(self.table, rec, self.heads)
        self.assertEqual(first.status, mc.VERIFIED)
        self.assertEqual(second.status, "duplicate")
        self.assertEqual(self.table.health(100), mc.VERIFIED)


class AccessCheckTests(unittest.TestCase):
    def setUp(self):
        self.table = mc.LocationTable()
        self.table.map_chain(100, two_segment_block())
        self.heads = [mc.ReadHead("head-a", frontier=2000)]

    def test_access_interval_must_be_read(self):
        rec = mc.ChecksumRecord(
            100, 6, self.table.chain_generation(100),
            ((100, 1000, 3), (103, 1003, 3)),
            (mc.Interval(1000, 1003), mc.Interval(1005, 1006)),
            ("head-a",), digest="acc",
        )
        result = mc.apply_observation(
            self.table, rec, self.heads, [mc.AccessCheck(103, 1)]
        )
        self.assertEqual(result.status, mc.SUSPECT)
        self.assertEqual(result.reason, "access_check_not_read")
        self.assertEqual(result.defect_windows, [{"pba": 1003, "nblocks": 1}])

    def test_access_interval_outside_record_is_refused(self):
        rec = mc.ChecksumRecord(
            100, 6, self.table.chain_generation(100),
            ((100, 1000, 3), (103, 1003, 3)),
            (mc.Interval(1000, 1006),), ("head-a",), digest="acc2",
        )
        result = mc.apply_observation(
            self.table, rec, self.heads, [mc.AccessCheck(200, 1)]
        )
        self.assertEqual(result.reason, "no_access_check_overlap")

    def test_access_interval_fully_read_verifies(self):
        rec = mc.ChecksumRecord(
            100, 6, self.table.chain_generation(100),
            ((100, 1000, 3), (103, 1003, 3)),
            (mc.Interval(1000, 1006),), ("head-a",), digest="acc3",
        )
        result = mc.apply_observation(
            self.table, rec, self.heads, [mc.AccessCheck(100, 6)]
        )
        self.assertEqual(result.status, mc.VERIFIED)


class SkipTests(unittest.TestCase):
    def setUp(self):
        self.table = mc.LocationTable()
        self.table.map_chain(100, two_segment_block())
        self.heads = [mc.ReadHead("head-a", frontier=2000)]

    def test_skip_downgrades_blocks_it_cuts(self):
        result = mc.apply_skip(
            self.table, mc.SkipReceipt(1002, 1004, "head-a", self.table.generation)
        )
        self.assertEqual(result.affected, [100])
        self.assertEqual(self.table.health(100), mc.SUSPECT)
        self.assertEqual(
            [w.to_tuple() for w in self.table.defect_windows(100)], [(1002, 1004)]
        )

    def test_skip_after_verification_downgrades(self):
        rec = mc.ChecksumRecord(
            100, 6, self.table.chain_generation(100),
            ((100, 1000, 3), (103, 1003, 3)),
            (mc.Interval(1000, 1006),), ("head-a",), digest="pre",
        )
        self.assertEqual(
            mc.apply_observation(self.table, rec, self.heads).status, mc.VERIFIED
        )
        result = mc.apply_skip(
            self.table, mc.SkipReceipt(1002, 1004, "head-a", self.table.generation)
        )
        self.assertEqual(result.affected, [100])
        self.assertEqual(self.table.health(100), mc.SUSPECT)

    def test_skip_before_reverification_is_ignored(self):
        mc.apply_skip(
            self.table, mc.SkipReceipt(1002, 1004, "head-a", self.table.generation)
        )
        self.assertEqual(self.table.health(100), mc.SUSPECT)
        # A later checker pass re-reads the whole chain (including the skipped
        # sectors); its generation out-ranks the stale skip receipt.
        self.table.advance_generation("recheck-pass")
        rec = mc.ChecksumRecord(
            100, 6, self.table.generation,
            ((100, 1000, 3), (103, 1003, 3)),
            (mc.Interval(1000, 1006),), ("head-a",), digest="reverify",
        )
        self.assertEqual(
            mc.apply_observation(self.table, rec, self.heads).status, mc.VERIFIED
        )
        self.assertEqual(self.table.health(100), mc.VERIFIED)

    def test_read_contradicting_later_skip_is_refused(self):
        mc.apply_skip(
            self.table, mc.SkipReceipt(1004, 1006, "head-a", self.table.generation)
        )
        rec = mc.ChecksumRecord(
            100, 6, self.table.chain_generation(100),
            ((100, 1000, 3), (103, 1003, 3)),
            (mc.Interval(1000, 1006),), ("head-a",), digest="contra",
        )
        result = mc.apply_observation(self.table, rec, self.heads)
        self.assertEqual(result.status, "refused")
        self.assertEqual(result.reason, "read_contradicts_skip")


class BackfillTests(unittest.TestCase):
    def setUp(self):
        self.table = mc.LocationTable(mc.PatchArea([(9000, 9010)], slot_size=1))
        self.table.map_chain(
            100,
            [
                mc.MappedSegment(100, 1000, 2),
                mc.MappedSegment(102, 1002, 2),
                mc.MappedSegment(104, 1004, 2),
            ],
        )
        self.area = self.table.patch_area
        self.record = mc.ChecksumRecord(
            100, 6, self.table.chain_generation(100),
            ((100, 1000, 2), (102, 1002, 2), (104, 1004, 2)),
            (mc.Interval(1000, 1002), mc.Interval(1004, 1006)),
            ("head-a",), digest="bf-1",
        )

    def test_backfill_covers_multiple_segments(self):
        result = mc.apply_backfill(
            self.table, self.area, self.record, gaps=[(102, 2)]
        )
        self.assertEqual(result.status, "applied")
        self.assertEqual(result.patched, [{
            "lba": 102, "nblocks": 2, "pba": 9000, "slot_id": 0, "source": "bf-1",
        }])
        self.assertEqual(self.area.free_blocks(), 8)
        segs = self.table.chain(100)
        self.assertEqual(
            [(s.lba, s.pba, s.nblocks, s.patched_by) for s in segs],
            [(100, 1000, 2, None), (102, 9000, 2, 0), (104, 1004, 2, None)],
        )

    def test_default_gaps_are_the_unread_chain_lbas(self):
        result = mc.apply_backfill(self.table, self.area, self.record)
        self.assertEqual(result.patched[0]["lba"], 102)
        self.assertEqual(result.patched[0]["nblocks"], 2)

    def test_replay_allocates_no_slot(self):
        first = mc.apply_backfill(self.table, self.area, self.record, gaps=[(102, 2)])
        self.assertEqual(first.allocated, 1)
        snapshot = self.table.to_dict()
        second = mc.apply_backfill(self.table, self.area, self.record, gaps=[(102, 2)])
        self.assertEqual(second.status, "already_applied")
        self.assertEqual(second.slots, [])
        self.assertEqual(self.area.free_blocks(), 8)
        self.assertEqual(self.table.to_dict(), snapshot)

    def test_already_patched_subsegment_keeps_source(self):
        mc.apply_backfill(self.table, self.area, self.record, gaps=[(102, 2)])
        other = mc.ChecksumRecord(
            100, 6, self.table.chain_generation(100),
            tuple((s.lba, s.pba, s.nblocks) for s in self.table.chain(100)),
            (mc.Interval(1000, 1006),), ("head-a",), digest="bf-2",
        )
        result = mc.apply_backfill(
            self.table, self.area, other, gaps=[(102, 2)]
        )
        self.assertEqual(result.patched, [])
        self.assertEqual(result.kept[0]["source"], "bf-1")
        self.assertEqual(result.status, "applied")
        # bf-2 covered everything and is not itself patched further
        self.assertEqual(self.table.patch_source(0), "bf-1")

    def test_insufficient_space_is_atomic(self):
        tiny = mc.PatchArea([(9000, 9001)], slot_size=1)
        self.table._patch_area = tiny
        before = self.table.to_dict()
        result = mc.apply_backfill(self.table, tiny, self.record, gaps=[(102, 2)])
        self.assertEqual(result.status, "refused")
        self.assertEqual(result.reason, "insufficient_patch_space")
        self.assertEqual(self.table.to_dict(), before)
        self.assertEqual(tiny.free_blocks(), 1)

    def test_stale_backfill_is_refused(self):
        self.table.map_chain(
            100,
            [
                mc.MappedSegment(100, 1000, 2),
                mc.MappedSegment(102, 1002, 2),
                mc.MappedSegment(104, 1010, 2),
            ],
        )
        before = self.table.to_dict()
        result = mc.apply_backfill(self.table, self.area, self.record, gaps=[(102, 2)])
        self.assertEqual(result.status, "refused")
        self.assertEqual(result.reason, "chain_stale")
        self.assertEqual(self.table.to_dict(), before)

    def test_gap_outside_record_is_rejected(self):
        with self.assertRaises(ValueError):
            mc.apply_backfill(self.table, self.area, self.record, gaps=[(106, 1)])

    def test_state_round_trip_preserves_patch_provenance(self):
        mc.apply_backfill(self.table, self.area, self.record, gaps=[(102, 2)])
        state = json.loads(json.dumps(self.table.to_dict()))
        restored = mc.LocationTable.from_dict(state)
        self.assertEqual(restored.to_dict(), self.table.to_dict())
        self.assertEqual(restored.patch_source(0), "bf-1")


class LateOldChecksumAcrossTwoSegmentsTests(unittest.TestCase):
    """The headline scenario: an old checksum spanning two segments arrives late."""

    def test_late_record_is_refused_and_block_needs_review(self):
        table = mc.LocationTable()
        heads = [mc.ReadHead("head-a", frontier=2000)]
        table.map_chain(100, two_segment_block())
        gen = table.chain_generation(100)

        old = mc.ChecksumRecord(
            100, 6, gen, ((100, 1000, 3), (103, 1003, 3)),
            (mc.Interval(1000, 1001), mc.Interval(1005, 1006)),
            ("head-a",), digest="old-two-seg",
        )
        # the old record is read, then the mapping moves segment B
        table.map_chain(100, two_segment_block(b=(1010, 3)))
        result = mc.apply_observation(table, old, heads)
        self.assertEqual(result.status, "refused")
        self.assertEqual(result.reason, "chain_stale")

        review = mc.needs_review(table)
        self.assertEqual([r["lba"] for r in review], [100])
        self.assertIn("mapping_changed_since_verification", review[0]["reasons"])

    def test_same_generation_but_unread_middle_stays_suspect(self):
        table = mc.LocationTable()
        heads = [mc.ReadHead("head-a", frontier=2000)]
        table.map_chain(100, two_segment_block())
        rec = mc.ChecksumRecord(
            100, 6, table.chain_generation(100),
            ((100, 1000, 3), (103, 1003, 3)),
            (mc.Interval(1000, 1001), mc.Interval(1005, 1006)),
            ("head-a",), digest="partial-gap",
        )
        result = mc.apply_observation(table, rec, heads)
        self.assertEqual(result.status, mc.SUSPECT)
        self.assertEqual(
            [w.to_tuple() for w in table.defect_windows(100)],
            [(1001, 1005)],
        )

    def test_demo_reports_block_still_under_review(self):
        report = mc.run_demo()
        self.assertEqual(report["block_health"], mc.SUSPECT)
        self.assertIn(100, report["still_needs_review"])
        late = [r for r in report["records"] if r["kind"] == "checksum"][0]
        self.assertEqual(late["status"], "refused")
        self.assertEqual(late["reason"], "chain_stale")
        json.dumps(report)  # report is JSON-serialisable


if __name__ == "__main__":
    unittest.main()
