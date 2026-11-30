import random
import unittest

from hll_merge import (
    HLLPrecisionError,
    build_registers,
    dense_report,
    estimate,
    fold_registers,
    fold_sparse,
    hash64,
    merge_reports,
    max_mergeable_precision,
    placement,
    report_from_registers,
    sparse_report,
    verify_merge_against_hashes,
)
from hll_merge.core import ShardReport

ALL_ZERO = 0
ALL_ONE = (1 << 64) - 1


def random_hashes(n, seed=1234):
    rnd = random.Random(seed)
    return [rnd.getrandbits(64) for _ in range(n)]


class PlacementTests(unittest.TestCase):
    def test_index_uses_leading_p_bits(self):
        h = 0b1011_0000 << 56
        index, _ = placement(h, 4)
        self.assertEqual(index, 0b1011)

    def test_rho_counts_zeros_before_first_one_plus_one(self):
        # p=1: index is the top bit; the suffix starts with three zeros.
        h = (0b1 << 63) | (0b0001 << 59)
        index, rho = placement(h, 1)
        self.assertEqual(index, 1)
        self.assertEqual(rho, 4)  # three leading zeros, +1

    def test_rho_pair(self):
        p = 8
        suffix = 0b001 << 53  # two leading zeros in the 56-bit suffix
        h = (0xAB << 56) | suffix
        index, rho = placement(h, p)
        self.assertEqual(index, 0xAB)
        self.assertEqual(rho, 3)

    def test_all_zero_suffix_uses_suffix_width_plus_one(self):
        p = 10
        index, rho = placement(ALLL := 0, p)
        self.assertEqual(index, 0)
        self.assertEqual(rho, 64 - p + 1)

    def test_all_zero_suffix_with_nonzero_index(self):
        p = 6
        h = 0b101010 << 58
        index, rho = placement(h, p)
        self.assertEqual(index, 0b101010)
        self.assertEqual(rho, 64 - p + 1)

    def test_all_one_hash_has_rho_one(self):
        index, rho = placement(ALL_ONE, 12)
        self.assertEqual(index, (1 << 12) - 1)
        self.assertEqual(rho, 1)

    def test_register_values_are_bounded(self):
        for p in (1, 8, 16, 32):
            for h in (0, ALL_ONE, 1 << 63, 0x0000_0000_FFFF_FFFF):
                _, rho = placement(h, p)
                self.assertGreaterEqual(rho, 1)
                self.assertLessEqual(rho, 64 - p + 1)

    def test_invalid_precision(self):
        with self.assertRaises(HLLPrecisionError):
            placement(0, 0)
        with self.assertRaises(HLLPrecisionError):
            placement(0, 33)
        with self.assertRaises(HLLPrecisionError):
            placement(0, True)  # bool is not an acceptable int precision

    def test_hash_is_stable_and_seed_scoped(self):
        self.assertEqual(hash64("tenant:a", "seed-1"), hash64("tenant:a", "seed-1"))
        self.assertNotEqual(hash64("tenant:a", "seed-1"), hash64("tenant:a", "seed-2"))
        self.assertNotEqual(hash64("tenant:a", "seed-1"), hash64("tenant:b", "seed-1"))
        self.assertTrue(0 <= hash64("x") <= ALL_ONE)


class BuildTests(unittest.TestCase):
    def test_build_places_max_rho_per_register(self):
        p = 4
        # Same bucket, different rho.
        near = (0x1 << 60) | (1 << 55)  # suffix starts 0..01 -> rho 5
        far = (0x1 << 60) | 1  # suffix 0..01 -> rho 60
        regs = build_registers([near, far], p)
        self.assertEqual(regs[0x1], 60)
        self.assertEqual(sum(regs), 60)

    def test_build_deduplicates(self):
        regs = build_registers([7, 7, 7], 8)
        self.assertEqual(regs, build_registers([7], 8))

    def test_empty_input_gives_all_zero(self):
        self.assertEqual(build_registers([], 5), [0] * 32)

    def test_wrong_size_rejected(self):
        with self.assertRaises(HLLPrecisionError):
            report_from_registers("s", [0] * 7, 3)


class FoldTests(unittest.TestCase):
    def test_fold_matches_direct_build_at_every_precision(self):
        hashes = random_hashes(5000)
        for p_high in (9, 11, 13, 16):
            high = build_registers(hashes, p_high)
            for p_low in range(1, p_high + 1):
                self.assertEqual(
                    fold_registers(high, p_high, p_low),
                    build_registers(hashes, p_low),
                    msg=f"fold {p_high}->{p_low}",
                )

    def test_fold_identity(self):
        high = build_registers(random_hashes(500), 10)
        self.assertEqual(fold_registers(high, 10, 10), high)

    def test_fold_one_bit_adds_one_to_rho(self):
        p_high = 4
        # bucket 0b0010 with rho 1; the dropped low index bit is 0, so it becomes
        # a leading zero of the new suffix and rho grows to 2.
        regs = [0] * 16
        regs[0b0010] = 1
        folded = fold_registers(regs, p_high, 3)
        self.assertEqual(folded[0b001], 2)

    def test_fold_dropped_one_bit_does_not_increase_rho(self):
        p_high = 4
        # bucket 0b0011: dropped low bit is 1, so the first new suffix bit is 1
        # and rho stays 1 even though the old suffix began with zeros.
        regs = [0] * 16
        regs[0b0011] = 1
        folded = fold_registers(regs, p_high, 3)
        self.assertEqual(folded[0b001], 1)

    def test_fold_zero_dropped_bits_keeps_rho_and_shifts(self):
        p_high = 5
        regs = [0] * 32
        regs[0b01100] = 7  # low two bits 00 -> rho + 2
        folded = fold_registers(regs, p_high, 3)
        self.assertEqual(folded[0b011], 9)

    def test_fold_leading_one_in_dropped_bits_caps_rho(self):
        p_high = 6
        # dropped low bits 0b100 -> first 1 at distance 1 from the left -> rho 1
        regs = [0] * 64
        regs[0b001100] = 40
        folded = fold_registers(regs, p_high, 3)
        self.assertEqual(folded[0b001], 1)

    def test_fold_empty_buckets_independently(self):
        p_high = 6
        regs = [0] * 64
        # Only one non-empty bucket; all others are empty and must not set a
        # floor of d (which would be the value for a hash whose dropped bits are
        # non-zero but whose prefix is unknown).
        regs[0b101010] = 2
        folded = fold_registers(regs, p_high, 3)
        # dropped bits 0b010: first 1 is at position 2 from the left -> rho 2.
        self.assertEqual(folded, [0, 0, 0, 0, 0, 2, 0, 0])
        self.assertEqual(folded.count(0), 7)

    def test_all_empty_stays_empty(self):
        self.assertEqual(fold_registers([0] * 64, 6, 2), [0] * 4)

    def test_fold_multiple_buckets_take_max(self):
        p_high = 4
        regs = [0] * 16
        regs[0b0000] = 5  # -> target 0b00, +2 = 7
        regs[0b0001] = 1  # dropped bits 01 -> rho 1 -> target 0b00
        regs[0b0010] = 1  # dropped bits 10 -> rho 1 -> target 0b00
        regs[0b0011] = 1  # dropped bits 11 -> rho 1 -> target 0b00
        folded = fold_registers(regs, p_high, 2)
        self.assertEqual(folded[0b00], 7)

    def test_fold_upward_rejected(self):
        with self.assertRaises(HLLPrecisionError):
            fold_registers([0] * 8, 3, 4)

    def test_fold_sparse_equals_dense(self):
        hashes = random_hashes(2000, seed=9)
        for p in (3, 7, 11):
            self.assertEqual(fold_sparse(hashes, p), build_registers(hashes, p))


class MergeAgainstDirectTests(unittest.TestCase):
    def test_dense_and_sparse_reports_match_direct_build(self):
        hashes = random_hashes(8000, seed=77)
        half = len(hashes) // 2
        shards = [
            dense_report("hi-a", hashes[:half], 12),
            sparse_report("sparse-b", hashes[half:]),
        ]
        for p_low in (4, 6, 8, 10):
            merged = merge_reports(shards, p_low)
            direct = build_registers(hashes, p_low)
            self.assertEqual(merged.registers, tuple(direct), msg=f"p_low={p_low}")
            self.assertAlmostEqual(
                estimate(merged.registers),
                estimate(direct),
                delta=1e-9 * max(1.0, estimate(direct)),
            )

    def test_mixed_precision_generations_fold_exactly(self):
        hashes = random_hashes(6000, seed=5)
        third = len(hashes) // 3
        shards = [
            dense_report("gen-old", hashes[:third], 10),
            dense_report("gen-mid", hashes[third : 2 * third], 13),
            sparse_report("edge", hashes[2 * third :]),
        ]
        for p_low in (5, 7, 9):
            result = verify_merge_against_hashes(shards, p_low)
            self.assertTrue(result["registers_equal"], msg=f"p_low={p_low}")
            self.assertTrue(result["estimates_equal"])

    def test_compare_with_direct_reports_estimates(self):
        hashes = random_hashes(3000, seed=11)
        merged = merge_reports([dense_report("a", hashes, 11)], 7)
        report = merged_estimates(merged)
        self.assertTrue(report["registers_equal"])
        self.assertEqual(report["merged_estimate"], report["direct_estimate"])

    def test_unverifiable_report_has_no_live_hashes(self):
        merged = merge_reports(
            [report_from_registers("opaque", [1] * 8, 3)], 3
        )
        self.assertFalse(merged.verifiable)
        self.assertIsNone(merged.live_hashes)
        with self.assertRaises(ValueError):
            verify_merge_against_hashes(
                [report_from_registers("opaque", [1] * 8, 3)], 3
            )


def merged_estimates(merged):
    from hll_merge import compare_with_direct

    return compare_with_direct(merged)


class ReplacementTests(unittest.TestCase):
    def test_later_generation_replaces_same_shard(self):
        h1 = 0x3000000000000001  # bucket 0x3, huge rho
        h2 = 0x4800000000000000  # bucket 0x4, rho 1
        old = dense_report("shard-1", [h1], 4)
        new = dense_report("shard-1", [h2], 4)
        replaced = merge_reports([old, new], 4)
        accumulated = merge_reports([old, new], 4, replace=False)
        self.assertEqual(replaced.live_shards, ("shard-1",))
        self.assertEqual(replaced.registers[0x3], 0)
        self.assertEqual(replaced.registers[0x4], 1)
        self.assertEqual(accumulated.registers[0x3], 60)
        self.assertGreater(accumulated.estimate(), replaced.estimate())

    def test_replacement_may_lower_estimate(self):
        h_high = 0x3000000000000001  # bucket 3 rho 60 at p=4
        h_other = 0x4800000000000000
        before = merge_reports(
            [dense_report("s1", [h_high], 4), dense_report("s2", [h_other], 4)], 4
        )
        after = merge_reports(
            [
                dense_report("s1", [h_high], 4),
                dense_report("s2", [h_other], 4),
                dense_report("s1", [h_other], 4),  # s1 refreshed, lost h_high
            ],
            4,
        )
        self.assertGreater(before.estimate(), after.estimate())
        self.assertEqual(after.registers[0x3], 0)
        self.assertEqual(after.registers[0x4], 1)

    def test_replacement_order_changes_provenance_and_result(self):
        a = hash64("value-a", "seed")
        b = hash64("value-b", "seed")
        # shard s1 first contributes a, then b; shard s2 contributes a.
        order_1 = [
            sparse_report("s1", [a]),
            sparse_report("s2", [b]),
            sparse_report("s1", [b]),
        ]
        order_2 = [
            sparse_report("s1", [b]),
            sparse_report("s2", [a]),
        ]
        m1 = merge_reports(order_1, 6)
        m2 = merge_reports(order_2, 6)
        self.assertEqual(m1.live_hashes, (b,))
        self.assertEqual(set(m2.live_hashes), {a, b})
        self.assertNotEqual(estimate(m1.registers), estimate(m2.registers))

    def test_replacement_is_exact_against_surviving_hashes(self):
        hashes = random_hashes(4000, seed=21)
        newer = random_hashes(1500, seed=22)
        reports = [
            dense_report("s1", hashes, 11),
            sparse_report("s2", hashes[:500]),
            dense_report("s1", newer, 13),  # replaces the whole s1 generation
        ]
        for p_low in (5, 8, 10):
            merged = merge_reports(reports, p_low)
            expected_hashes = sorted(set(newer) | set(hashes[:500]))
            self.assertEqual(list(merged.live_hashes), expected_hashes)
            self.assertEqual(merged.registers, tuple(build_registers(expected_hashes, p_low)))

    def test_no_replacement_accumulates_all(self):
        hashes = random_hashes(2000, seed=31)
        reports = [
            dense_report("s1", hashes[:1000], 9),
            dense_report("s1", hashes[1000:], 9),
        ]
        merged = merge_reports(reports, 9, replace=False)
        self.assertEqual(merged.registers, tuple(build_registers(hashes, 9)))
        self.assertEqual(sorted(merged.live_shards), ["s1", "s1"])


class ValidationTests(unittest.TestCase):
    def test_reports_from_different_seeds_cannot_merge(self):
        with self.assertRaises(HLLPrecisionError):
            merge_reports(
                [
                    dense_report("a", [1, 2], 4, seed="one"),
                    dense_report("b", [3, 4], 4, seed="two"),
                ],
                4,
            )

    def test_reports_from_different_windows_cannot_merge(self):
        with self.assertRaises(HLLPrecisionError):
            merge_reports(
                [
                    sparse_report("a", [1], window="2026-12-01T00"),
                    sparse_report("b", [2], window="2026-12-01T01"),
                ],
                4,
            )

    def test_same_seed_and_window_merge_fine(self):
        merged = merge_reports(
            [
                sparse_report("a", [1, 2], seed="s", window="w"),
                dense_report("b", [3, 4], 4, seed="s", window="w"),
            ],
            4,
        )
        self.assertEqual(len(merged.live_hashes), 4)

    def test_mismatched_register_size_rejected(self):
        with self.assertRaises(HLLPrecisionError):
            ShardReport("s", 4, (0,) * 8, None)

    def test_sparse_report_cannot_carry_registers(self):
        with self.assertRaises(HLLPrecisionError):
            ShardReport("s", None, (0,) * 8, None)

    def test_report_hashes_must_match_registers(self):
        with self.assertRaises(HLLPrecisionError):
            report_from_registers("s", [0] * 8, 3, hashes=[ALL_ONE])

    def test_replacing_with_new_shard_id_keeps_both(self):
        merged = merge_reports(
            [sparse_report("a", [1]), sparse_report("b", [2])], 4
        )
        self.assertEqual(merged.live_shards, ("a", "b"))
        self.assertEqual(len(merged.registers), 16)

    def test_folding_below_dense_precision_rejected_with_context(self):
        reports = [dense_report("wide", [1, 2], 10), dense_report("narrow", [3], 6)]
        self.assertEqual(max_mergeable_precision(reports), 6)
        with self.assertRaises(HLLPrecisionError) as ctx:
            merge_reports(reports, 8)
        self.assertIn("narrow", str(ctx.exception))
        self.assertIn("highest agreed precision is 6", str(ctx.exception))
        # At or below the agreed precision the merge succeeds.
        self.assertEqual(len(merge_reports(reports, 6).registers), 64)

    def test_all_sparse_has_full_mergeable_precision(self):
        from hll_merge import MAX_PRECISION

        self.assertEqual(
            max_mergeable_precision([sparse_report("a", [1])]), MAX_PRECISION
        )


if __name__ == "__main__":
    unittest.main()
