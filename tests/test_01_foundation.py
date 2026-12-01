"""Foundation tests: round ids, config rules/mappings, checks, list digest."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import set_reconcile as sr  # noqa: E402
import reconcile as top_shim  # noqa: E402


class TestRoundId(unittest.TestCase):
    def test_create_parse_and_order(self):
        r1 = sr.RoundId.create(1, nonce="a" * 32, created_at=1.0)
        r2 = sr.RoundId.create(2, nonce="b" * 32, created_at=2.0)
        self.assertEqual(r1.value, "R00000001-" + "a" * 32)
        self.assertEqual(r1.sequence, 1)
        self.assertTrue(sr.RoundId.is_valid(str(r2)))
        self.assertLess(r1, r2)
        self.assertEqual(r1, sr.RoundId(r1.value))
        self.assertEqual(hash(r1), hash(sr.RoundId(r1.value)))
        self.assertEqual(str(r1), r1.value)

    def test_invalid_ids(self):
        for bad in ["", "R1-abc", "X00000001-" + "a" * 32, "R00000001-" + "Z" * 32, 123]:
            with self.assertRaises(sr.RoundIdError):
                sr.RoundId(bad)

    def test_create_bad_sequence_and_nonce(self):
        with self.assertRaises(sr.RoundIdError):
            sr.RoundId.create(-1)
        with self.assertRaises(sr.RoundIdError):
            sr.RoundId.create(1, nonce="not-hex")


class TestConfigAndMapping(unittest.TestCase):
    def test_default_config_fingerprint_stable(self):
        c1 = sr.ReconcileConfig()
        c2 = sr.ReconcileConfig()
        self.assertEqual(c1.fingerprint(), c2.fingerprint())
        self.assertEqual(len(c1.fingerprint()), 16)
        c3 = sr.ReconcileConfig(num_buckets=3)
        self.assertNotEqual(c1.fingerprint(), c3.fingerprint())

    def test_modulo_rule_partitions(self):
        cfg = sr.ReconcileConfig(num_buckets=7)
        rule = cfg.bucket_rule
        seen = set()
        for x in range(500):
            b = rule.bucket_for(x)
            self.assertIn(b, range(7))
            seen.add(b)
        self.assertEqual(seen, set(range(7)))
        self.assertEqual(sr.ModuloBucketRule(7).bucket_for(8), 1)

    def test_hash_rule_in_range_and_deterministic(self):
        rule = sr.HashBucketRule(num_buckets=5, salt=3)
        for x in range(300):
            self.assertIn(rule.bucket_for(x), range(5))
        self.assertEqual(rule.bucket_for(42), rule.bucket_for(42))

    def test_hash_mapping_three_distinct_in_bucket(self):
        for n in (3, 4, 8, 16):
            mapping = sr.HashThreeCellMapping(cells_per_bucket=n, seed=11)
            for bucket in range(5):
                for x in list(range(50)) + [2**63, 2**64 - 1]:
                    cells = mapping.cells_for(bucket, x)
                    self.assertEqual(len(cells), 3)
                    self.assertEqual(len(set(cells)), 3, (n, bucket, x, cells))
                    self.assertTrue(all(0 <= c < n for c in cells))

    def test_constant_and_explicit_mapping(self):
        m = sr.ConstantThreeCellMapping((2, 0, 1))
        self.assertEqual(m.cells_for(9, 123), (2, 0, 1))
        ex = sr.ExplicitThreeCellMapping({7: (0, 2, 4)})
        self.assertEqual(ex.cells_for(0, 7), (0, 2, 4))
        with self.assertRaises(KeyError):
            ex.cells_for(0, 8)
        with self.assertRaises(sr.ConfigError):
            sr.ExplicitThreeCellMapping({1: (0, 0, 1)})

    def test_config_rejects_bad_sizes_and_mismatch(self):
        with self.assertRaises(sr.ConfigError):
            sr.ReconcileConfig(cells_per_bucket=2)
        with self.assertRaises(sr.ConfigError):
            sr.ReconcileConfig(num_buckets=0)
        with self.assertRaises(sr.ConfigError):
            sr.ReconcileConfig(num_buckets=4, bucket_rule=sr.ModuloBucketRule(5))
        with self.assertRaises(sr.ConfigError):
            sr.ReconcileConfig(
                num_buckets=2,
                cells_per_bucket=3,
                cell_mapping=sr.ExplicitThreeCellMapping({1: (0, 1, 9)}),
            )

    def test_config_dict_roundtrip(self):
        cfg = sr.ReconcileConfig(
            num_buckets=3,
            cells_per_bucket=6,
            check_seed=12345,
            bucket_rule=sr.HashBucketRule(num_buckets=3, salt=7),
            cell_mapping=sr.ExplicitThreeCellMapping({1: (0, 1, 2), 2: (3, 4, 5)}),
        )
        restored = sr.ReconcileConfig.from_dict(cfg.to_dict())
        self.assertEqual(restored.fingerprint(), cfg.fingerprint())
        self.assertEqual(restored.cell_mapping.cells_for(0, 2), (3, 4, 5))

    def test_check_values_independent_and_bounded(self):
        cfg = sr.ReconcileConfig(check_seed=99)
        vals = {cfg.check_value(x) for x in range(1000)}
        self.assertGreater(len(vals), 990)
        for x in range(100):
            self.assertEqual(cfg.check_value(x), cfg.check_value(x))
            self.assertLessEqual(cfg.check_value(x), sr.MASK64)
        # Different seed -> different checks (overwhelmingly likely, and exact
        # for the chosen samples here).
        other = sr.ReconcileConfig(check_seed=100).check_value
        self.assertNotEqual(cfg.check_value(1), other(1))


class TestListDigest(unittest.TestCase):
    def test_injective_over_all_subsets(self):
        candidates = [10, 20, 30, 40]
        digests = {}
        for mask in range(1 << len(candidates)):
            confirmed = [candidates[i] for i in range(len(candidates)) if mask >> i & 1]
            d = sr.ListDigest.of_ids("R1", 0, candidates, confirmed)
            self.assertEqual(d.mask, mask)
            self.assertNotIn(d.mask, digests)
            digests[d.mask] = d
            # bitset round trip
            restored = sr.ListDigest.from_bitset("R1", 0, len(candidates), d.bitset_bytes())
            self.assertTrue(restored.matches(d))
        self.assertEqual(len(digests), 16)

    def test_tag_stable_and_domain_separated(self):
        d1 = sr.ListDigest.of_ids("R1", 0, [1, 2], [1])
        d2 = sr.ListDigest.of_ids("R1", 0, [1, 2], [1])
        d3 = sr.ListDigest.of_ids("R1", 1, [1, 2], [1])
        self.assertEqual(d1.tag(), d2.tag())
        self.assertNotEqual(d1.tag(), d3.tag())
        self.assertEqual(len(d1.tag()), 32)
        self.assertEqual(len(d1.hexdigest()), 64)

    def test_rejects_unknown_id_and_bad_mask(self):
        with self.assertRaises(sr.ReconcileError):
            sr.ListDigest.of_ids("R1", 0, [1, 2], [3])
        with self.assertRaises(sr.ReconcileError):
            sr.ListDigest("R1", 0, 2, 4)  # mask bit 2 outside 2 candidates

    def test_top_level_shim(self):
        self.assertIs(top_shim.ReconciliationEndpoint, sr.ReconciliationEndpoint)
        self.assertIs(top_shim.ReconcileConfig, sr.ReconcileConfig)


if __name__ == "__main__":
    unittest.main(verbosity=2)
