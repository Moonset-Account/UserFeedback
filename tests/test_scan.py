"""Tests for block summaries, merge-from-any-initial-value semantics,
single-block replacement read isolation, prefix bit strings and the earliest
invalid row.  All inputs are synthetic and local."""
import unittest

from minifloat_scan import BlockSummary, MiniFloat, ParallelScan, RowSource
from minifloat_scan.format import FINITE, INF, INVALID, FloatValue
from minifloat_scan.scan import merge_block_summaries


class TestSingleBlockSummary(unittest.TestCase):
    def setUp(self):
        self.fmt = MiniFloat(4, 3)

    def test_empty_block(self):
        block = BlockSummary(self.fmt, [])
        self.assertEqual(len(block), 0)
        self.assertEqual(block.run(), [])
        self.assertEqual(block.prefix_state(0), FloatValue.finite(0))
        self.assertIsNone(block.first_invalid_row())

    def test_prefix_states_match_manual_scan(self):
        rows = ["00000001", "00000010", "00000100"]  # k = 1, 2, 4
        block = BlockSummary(self.fmt, rows)
        # Sums stay inside the unit-spaced subnormal grid: 1, 3, 7, all exact.
        expected = [
            FloatValue.finite(1),
            FloatValue.finite(3),
            FloatValue.finite(7),
        ]
        self.assertEqual(block.run(), expected)
        self.assertEqual(block.prefix_state(0), FloatValue.finite(0))
        self.assertEqual(block.prefix_state(2), FloatValue.finite(3))
        self.assertEqual(block.prefix_bitstring(3), "00000111")  # k=7
        with self.assertRaises(IndexError):
            block.prefix_state(4)

    def test_resume_from_any_legal_initial_value(self):
        rows = ["00000001", "00000010"]
        block = BlockSummary(self.fmt, rows)
        initial = FloatValue.finite(8)
        # 8 + 1 = 9 (an exact integer grid point), then 9 + 2 = 11.
        states = block.run(initial)
        self.assertEqual(
            states, [FloatValue.finite(9), FloatValue.finite(11)]
        )
        self.assertEqual(
            block.prefix_state(2, initial), FloatValue.finite(11)
        )
        # Initial infinity propagates until an invalid operation.
        inf_init = FloatValue.infinity()
        states = block.run(inf_init)
        self.assertEqual(states, [inf_init, inf_init])
        # Invalid initial value is not a legal starting point.
        with self.assertRaises(ValueError):
            block.run(FloatValue.invalid())

    def test_negative_zero_initial_encoded(self):
        block = BlockSummary(self.fmt, ["00000000"])
        state = block.prefix_state(1, FloatValue.finite(0, True))
        # -0 + +0 -> +0 under the sign rule (and sign stays false).
        self.assertTrue(state.is_zero)
        self.assertFalse(state.negative)


class TestParallelMerge(unittest.TestCase):
    def setUp(self):
        self.fmt = MiniFloat(4, 3)

    def test_merged_scan_equals_flat_scan(self):
        all_rows = [
            "00000001", "00000010", "00000100", "00001000", "00010000",
        ]
        flat = BlockSummary(self.fmt, all_rows).run()

        scan = ParallelScan(self.fmt)
        scan.add_block(all_rows[:2], block_id="a")
        scan.add_block(all_rows[2:], block_id="b")
        self.assertEqual(scan.block_ids, ("a", "b"))
        self.assertEqual(len(scan), 5)
        self.assertEqual(scan.all_states(), flat)
        self.assertEqual(
            merge_block_summaries(
                self.fmt,
                [scan.block_summary("a"), scan.block_summary("b")],
            ),
            flat,
        )

    def test_arbitrary_prefix_queries_across_blocks(self):
        rows_a = ["00000001", "00000010"]          # -> k=1, 3
        # then 3+4=7, 7+8=15, 15+16=31 -> tie midpoint between 30 and 32,
        # 32 has the even LSB at gap 2, so the result is 32.
        rows_b = ["00000100", "00001000", "00010000"]
        scan = ParallelScan(self.fmt)
        scan.add_block(rows_a, "a")
        scan.add_block(rows_b, "b")
        expected = [
            FloatValue.finite(1),
            FloatValue.finite(3),
            FloatValue.finite(7),
            FloatValue.finite(15),
            FloatValue.finite(32),
        ]
        for length in range(6):
            self.assertEqual(scan.prefix_state(length),
                             FloatValue.finite(0) if length == 0
                             else expected[length - 1])
        self.assertEqual(scan.prefix_bitstring(0), "00000000")
        # k=32 = s=8 << exp_field 3 -> exponent field 3 (0011), fraction 000.
        self.assertEqual(scan.prefix_bitstring(5), "00011000")
        with self.assertRaises(IndexError):
            scan.prefix_state(6)

    def test_merge_continues_from_legal_initial(self):
        scan = ParallelScan(self.fmt)
        scan.add_block(["00000001", "00000010"], "a")
        initial = FloatValue.finite(16)
        # In the gap-2 region 17 is a tie midpoint between 16 (even) and
        # 18 -> 16; then 16 + 2 = 18 exactly.
        states = scan.all_states(initial)
        self.assertEqual(
            states, [FloatValue.finite(16), FloatValue.finite(18)]
        )
        self.assertEqual(
            scan.prefix_state(2, initial), FloatValue.finite(18)
        )

    def test_invalid_state_sticky_across_block_boundary(self):
        scan = ParallelScan(self.fmt)
        # Block a ends with infinity cancellation at its last row.
        scan.add_block(
            ["01111000", "11111000"],  # +inf then -inf -> invalid at row 1
            "a",
        )
        scan.add_block(["00000001", "00010000", "01111000"], "b")
        self.assertEqual(scan.first_invalid_row(), 1)
        self.assertEqual(scan.first_invalid_row_one_based(), 2)
        states = scan.all_states()
        self.assertTrue(all(s.kind == INVALID for s in states[1:]))
        # Prefix queries inside later blocks remain invalid, and the raw
        # bit string is the canonical invalid encoding.
        self.assertEqual(scan.prefix_state(4).kind, INVALID)
        self.assertEqual(scan.prefix_bitstring(4), "01111001")
        # Block-local view reports the same event with a local index.
        self.assertEqual(scan.block_summary("a").first_invalid_row(), 1)
        self.assertIsNone(scan.block_summary("b").first_invalid_row())

    def test_no_invalid_row_when_clean(self):
        scan = ParallelScan(self.fmt)
        scan.add_block(["00000001"], "a")
        scan.add_block(["00000010"], "b")
        self.assertIsNone(scan.first_invalid_row())
        self.assertIsNone(scan.first_invalid_row_one_based())


class TestBlockReplacement(unittest.TestCase):
    def setUp(self):
        self.fmt = MiniFloat(4, 3)

    def test_replace_only_rereads_that_blocks_source(self):
        src_a = RowSource(["00000001", "00000010"], name="a")
        src_b = RowSource(["00000100", "00001000"], name="b")
        src_c = RowSource(["00010000"], name="c")
        scan = ParallelScan(self.fmt)
        id_a = scan.add_block_from_source(src_a)
        id_b = scan.add_block_from_source(src_b)
        id_c = scan.add_block_from_source(src_c)
        self.assertEqual([src_a.read_count, src_b.read_count, src_c.read_count],
                         [1, 1, 1])

        before = scan.all_states()
        # Replace block b with new raw rows; sources a and c are not touched.
        scan.replace_block(id_b, ["00000001", "00000001"])
        self.assertEqual([src_a.read_count, src_b.read_count, src_c.read_count],
                         [1, 1, 1])
        after = scan.all_states()
        self.assertNotEqual(before, after)
        self.assertEqual(len(after), len(before))

        # Re-reading replacement pulls only b's own source.
        scan.replace_block_from_source(id_b)
        self.assertEqual([src_a.read_count, src_b.read_count, src_c.read_count],
                         [1, 2, 1])
        self.assertEqual(scan.all_states(), before)

    def test_replace_unknown_block_and_missing_source(self):
        scan = ParallelScan(self.fmt)
        scan.add_block(["00000001"], "a")
        with self.assertRaises(KeyError):
            scan.replace_block("missing", ["00000010"])
        with self.assertRaises(KeyError):
            scan.replace_block_from_source("a")  # no source registered

    def test_duplicate_block_id_rejected(self):
        scan = ParallelScan(self.fmt)
        scan.add_block(["00000001"], "x")
        with self.assertRaises(ValueError):
            scan.add_block(["00000010"], "x")

    def test_replacement_preserves_order_and_geometry(self):
        scan = ParallelScan(self.fmt)
        scan.add_block(["00000001", "00000010"], "a")
        scan.add_block(["00000100"], "b")
        scan.add_block(["00001000", "00010000"], "c")
        scan.replace_block("b", ["00000111"])
        self.assertEqual(scan.block_ids, ("a", "b", "c"))
        offsets = scan._offsets()
        self.assertEqual(offsets, [0, 2, 3, 5])
        # Global row location still resolves to the right block.
        self.assertEqual(scan._locate(0), (0, 0))
        self.assertEqual(scan._locate(2), (1, 0))
        self.assertEqual(scan._locate(4), (2, 1))


class TestMixedBoundaryScenarios(unittest.TestCase):
    def setUp(self):
        self.fmt = MiniFloat(4, 3)

    def test_cancellation_then_invalid_remains_through_infinity(self):
        scan = ParallelScan(self.fmt)
        # "00100000" decodes to k=64 (exponent field 4, fraction 0);
        # 64 + 64 = 128 is an exact grid point.
        scan.add_block(["00100000", "00100000"], "a")
        # +inf added to finite 128, then -inf cancelling it -> invalid;
        # later rows, including another +inf, must all stay invalid.
        scan.add_block(
            ["01111000", "11111000", "00000001", "01111000"],
            "b",
        )
        states = scan.all_states()
        self.assertEqual(states[0], FloatValue.finite(64))
        self.assertEqual(states[1], FloatValue.finite(128))
        self.assertEqual(states[2], FloatValue.infinity())
        # Opposite infinities cancel at global row 3.
        self.assertEqual(states[3], FloatValue.invalid())
        self.assertTrue(all(s.kind == INVALID for s in states[3:]))
        self.assertEqual(scan.first_invalid_row(), 3)

    def test_subnormal_accumulation_chain(self):
        # All-subnormal rows with a unit-spaced grid: every partial sum of
        # k=1 inputs stays exact until it leaves the subnormal region.
        rows = ["00000001"] * 6  # six times k=1
        scan = ParallelScan(self.fmt)
        scan.add_block(rows[:3], "a")
        scan.add_block(rows[3:], "b")
        flat = BlockSummary(self.fmt, rows).run()
        self.assertEqual(scan.all_states(), flat)
        self.assertEqual([s.k for s in flat], [1, 2, 3, 4, 5, 6])

    def test_empty_blocks_interleaved(self):
        scan = ParallelScan(self.fmt)
        scan.add_block([], "empty1")
        scan.add_block(["00000100"], "a")
        scan.add_block([], "empty2")
        scan.add_block(["00001000"], "b")
        self.assertEqual(len(scan), 2)
        self.assertEqual(
            scan.all_states(),
            [FloatValue.finite(4), FloatValue.finite(12)],
        )
        # k=12: 12 = 0b1100 << 1, exponent field 2, fraction 100.
        self.assertEqual(scan.prefix_bitstring(2), "00001100")
        self.assertEqual(self.fmt.decode("00001100").k, 12)


if __name__ == "__main__":
    unittest.main()
