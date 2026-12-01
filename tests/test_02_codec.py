"""Tests for cell tables and the fixed-size binary/JSON summary codec."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import set_reconcile as sr  # noqa: E402
from set_reconcile.codec import summary_fixed_size  # noqa: E402


def make_config(**kw):
    kw.setdefault("num_buckets", 4)
    kw.setdefault("cells_per_bucket", 8)
    return sr.ReconcileConfig(**kw)


class TestCellTable(unittest.TestCase):
    def test_each_distinct_id_written_to_three_cells(self):
        cfg = make_config()
        candidates = list(range(100))
        confirmed = [3, 3, 7, 42]  # duplicates collapse
        groups = sr.group_candidates(candidates, cfg)
        total_writes = 0
        for b in range(cfg.num_buckets):
            table = sr.build_bucket_table(
                round_id="R",
                bucket=b,
                candidates_in_bucket=groups[b],
                confirmed_ids=confirmed,
                config=cfg,
            )
            for x in set(confirmed):
                if cfg.bucket_rule.bucket_for(x) != b:
                    continue
                mapped = cfg.cell_mapping.cells_for(b, x)
                self.assertEqual(len(set(mapped)), 3)
                for c in mapped:
                    self.assertGreaterEqual(table.cells[c].count, 1)
                    total_writes += 1
        # 3 distinct ids * 3 cells = 9 cell-write contributions.
        self.assertEqual(total_writes, 9)

    def test_cell_aggregates_manual(self):
        cfg = sr.ReconcileConfig(num_buckets=1, cells_per_bucket=3,
                                 cell_mapping=sr.ConstantThreeCellMapping((0, 1, 2)))
        table = sr.build_bucket_table(
            round_id="R", bucket=0, candidates_in_bucket=[1, 2],
            confirmed_ids=[1, 2], config=cfg,
        )
        ck1 = cfg.check_value(1)
        ck2 = cfg.check_value(2)
        for cell in table.cells:
            self.assertEqual(cell.count, 2)
            self.assertEqual(cell.id_xor, 1 ^ 2)
            self.assertEqual(cell.check_xor, ck1 ^ ck2)
        self.assertEqual(table.list_digest.mask, 0b11)


class TestCodec(unittest.TestCase):
    def test_binary_roundtrip(self):
        cfg = make_config()
        candidates = list(range(64))
        summary = sr.build_summary(
            round_id="R00000001-" + "c" * 32,
            candidates=candidates,
            confirmed={1, 2, 3, 40, 63},
            config=cfg,
        )
        data = summary.to_bytes()
        decoded = sr.SummaryMessage.from_bytes(data)
        self.assertEqual(decoded.round_id, summary.round_id)
        self.assertEqual(decoded.config_fingerprint, summary.config_fingerprint)
        self.assertEqual(decoded.cells_per_bucket, cfg.cells_per_bucket)
        self.assertEqual(len(decoded.buckets), cfg.num_buckets)
        for orig, got in zip(summary.buckets, decoded.buckets):
            self.assertEqual(got.bucket, orig.bucket)
            self.assertEqual([c.as_tuple() for c in got.cells],
                             [c.as_tuple() for c in orig.cells])
            self.assertTrue(got.list_digest.matches(orig.list_digest))

    def test_fixed_size_independent_of_confirmed_cardinality(self):
        cfg = make_config(num_buckets=3, cells_per_bucket=6)
        candidates = list(range(30))
        s_small = sr.build_summary(round_id="R1-" + "d" * 32, candidates=candidates,
                                   confirmed={1}, config=cfg)
        s_large = sr.build_summary(round_id="R1-" + "d" * 32, candidates=candidates,
                                  confirmed=set(range(30)), config=cfg)
        b_small, b_large = s_small.to_bytes(), s_large.to_bytes()
        self.assertEqual(len(b_small), len(b_large))
        groups = sr.group_candidates(candidates, cfg)
        expected = summary_fixed_size(
            round_id_len=len(("R1-" + "d" * 32).encode()),
            num_buckets=cfg.num_buckets,
            cells_per_bucket=cfg.cells_per_bucket,
            candidate_counts=[len(g) for g in groups],
        )
        self.assertEqual(len(b_small), expected)

    def test_json_message_roundtrips(self):
        cfg = make_config()
        summary = sr.build_summary(round_id="R", candidates=[1, 2, 3],
                                   confirmed={1}, config=cfg)
        restored = sr.SummaryMessage.from_dict(summary.to_dict())
        self.assertEqual(restored.config_fingerprint, summary.config_fingerprint)
        self.assertEqual(restored.buckets[0].list_digest.mask,
                         summary.buckets[0].list_digest.mask)

        req = sr.DetailRequest(round_id="R", request_id="q1", buckets=[0, 2], created_at=1.0)
        self.assertEqual(sr.DetailRequest.from_dict(req.to_dict()).buckets, [0, 2])
        resp = sr.DetailResponse(round_id="R", request_id="q1",
                                 buckets={0: [1, 2], 2: [9]}, created_at=1.0)
        restored_resp = sr.DetailResponse.from_dict(resp.to_dict())
        self.assertEqual(restored_resp.buckets, {0: [1, 2], 2: [9]})

    def test_codec_rejects_garbage(self):
        with self.assertRaises(sr.CodecError):
            sr.SummaryMessage.from_bytes(b"not a summary at all")
        good = sr.build_summary(round_id="R", candidates=[1], confirmed=[1],
                                config=sr.ReconcileConfig(num_buckets=1, cells_per_bucket=3))
        data = good.to_bytes()
        with self.assertRaises(sr.CodecError):
            sr.SummaryMessage.from_bytes(data[:-5])


if __name__ == "__main__":
    unittest.main(verbosity=2)
