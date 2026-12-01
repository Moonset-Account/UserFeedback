"""Tests for the storage-engine page encoder.

All expectations in this file are checked against independently computed
references: a brute-force search over all code-length assignments (per page)
and over all allowed page partitions (whole stream), plus one hand-computed
golden byte string.
"""

import itertools
import unittest

from page_encoder import (
    HEADER_GROUP_BITS,
    MAX_CODE_LEN_LIMIT,
    NUM_SYMBOLS,
    canonical_code,
    control_word,
    decode_page,
    decode_pages,
    encode_page,
    encode_pages,
    header_runs,
    optimal_code_lengths,
)


# ---------------------------------------------------------------------------
# Independent reference implementations (brute force, used only for checking)
# ---------------------------------------------------------------------------

def brute_force_best_plan(freqs, max_code_len):
    """Exhaustively try every length assignment for the present symbols.

    Returns (cost_bits, data_bits, runs, lengths) of the cheapest assignment,
    or None when nothing is feasible.
    """
    present = [s for s in range(NUM_SYMBOLS) if freqs[s]]
    unit = 1 << max_code_len
    best = None
    for combo in itertools.product(range(1, max_code_len + 1), repeat=len(present)):
        if sum(unit >> l for l in combo) >= unit:
            continue  # must stay prefix-incompatible with the control word
        lengths = [0] * NUM_SYMBOLS
        for symbol, length in zip(present, combo):
            lengths[symbol] = length
        data_bits = sum(freqs[s] * lengths[s] for s in present)
        runs = len(header_runs(lengths))
        cost = data_bits + HEADER_GROUP_BITS * runs
        if best is None or cost < best[0]:
            best = (cost, data_bits, runs, tuple(lengths))
    return best


def brute_force_min_data_bits(freqs, max_code_len):
    """Smallest achievable data bits ignoring the header cost."""
    present = [s for s in range(NUM_SYMBOLS) if freqs[s]]
    unit = 1 << max_code_len
    best = None
    for combo in itertools.product(range(1, max_code_len + 1), repeat=len(present)):
        if sum(unit >> l for l in combo) >= unit:
            continue
        data_bits = sum(f * l for f, l in zip((freqs[s] for s in present), combo))
        if best is None or data_bits < best:
            best = data_bits
    return best


def brute_force_best_stream(symbols, allowed, max_per_page, max_code_len):
    """Minimum total bytes over every allowed page partition."""
    n = len(symbols)
    best = [None]

    def rec(pos, total):
        if best[0] is not None and total >= best[0]:
            return
        if pos == n:
            best[0] = total
            return
        for end in range(pos + 1, min(n, pos + max_per_page) + 1):
            if end not in allowed:
                continue
            freqs = [0] * NUM_SYMBOLS
            for s in symbols[pos:end]:
                freqs[s] += 1
            plan = optimal_code_lengths(tuple(freqs), max_code_len)
            if plan is None:
                continue
            bits = plan.cost_bits + max_code_len  # + control word
            rec(end, total + (bits + 7) // 8)

    rec(0, 0)
    return best[0]


def bits_of(data):
    return [(byte >> shift) & 1 for byte in data for shift in range(7, -1, -1)]


# ---------------------------------------------------------------------------
# Header layout
# ---------------------------------------------------------------------------

class HeaderRunTests(unittest.TestCase):
    def test_maximal_runs(self):
        self.assertEqual(header_runs([3, 3, 0, 0, 0, 0, 0, 0]), [(3, 2), (0, 6)])
        self.assertEqual(header_runs([0] * 8), [(0, 8)])
        self.assertEqual(
            header_runs([1, 2, 1, 2, 1, 2, 1, 2]),
            [(1, 1), (2, 1), (1, 1), (2, 1), (1, 1), (2, 1), (1, 1), (2, 1)],
        )
        self.assertEqual(
            header_runs([2, 0, 0, 2, 2, 0, 0, 0]),
            [(2, 1), (0, 2), (2, 2), (0, 3)],
        )

    def test_golden_single_symbol_page(self):
        # symbols=[0], max_code_len=7 -> lengths (1,0,0,0,0,0,0,0).
        # header: run (1,1) -> 001 000, run (0,7) -> 000 110
        # data: canonical codeword of symbol 0 is "0"
        # control: 1111111 ; then zero padding to a whole byte.
        # bits: 001000 000110 0 1111111 0000
        page = encode_page([0], max_code_len=7)
        self.assertEqual(page, bytes([0x20, 0x67, 0xF0]))
        self.assertEqual(decode_page(page, max_code_len=7), [0])

    def test_header_end_determined_by_table_size(self):
        # The decoder must stop reading run groups exactly when the 8-entry
        # table is covered; a run of 8 zero lengths is a single 6-bit group.
        page = encode_page([3, 3, 3], max_code_len=7)
        plan = optimal_code_lengths((0, 0, 0, 3, 0, 0, 0, 0), 7)
        header_bits = plan.runs * HEADER_GROUP_BITS
        # Re-derive the header from the raw bytes and check it covers 8 slots.
        raw = bits_of(page)
        covered = 0
        groups = 0
        while covered < NUM_SYMBOLS:
            covered += int("".join(map(str, raw[groups * 6 + 3: groups * 6 + 6])), 2) + 1
            groups += 1
        self.assertEqual(groups * HEADER_GROUP_BITS, header_bits)
        self.assertEqual(covered, NUM_SYMBOLS)


# ---------------------------------------------------------------------------
# Canonical code and the reserved control word
# ---------------------------------------------------------------------------

class CanonicalCodeTests(unittest.TestCase):
    def test_canonical_assignment_order(self):
        # Assigned by (length, symbol number), counting up from zero.
        # Kraft sum: 1/4 + 1/2 + 1/8 = 7/8 < 1, room for the control word.
        codes = canonical_code((2, 1, 0, 3, 0, 0, 0, 0), max_code_len=7)
        self.assertEqual(codes[1], (0b0, 1))    # shortest length first
        self.assertEqual(codes[0], (0b10, 2))   # then by symbol number
        self.assertEqual(codes[3], (0b110, 3))

    def test_kraft_sum_must_leave_room_for_control(self):
        with self.assertRaises(ValueError):
            canonical_code((1, 1, 0, 0, 0, 0, 0, 0), max_code_len=7)  # sum == 1
        with self.assertRaises(ValueError):
            canonical_code((1, 2, 2, 0, 0, 0, 0, 0), max_code_len=7)  # sum > 1

    def test_no_data_codeword_prefix_comparable_with_control(self):
        # For a spread of frequency tables, no emitted data codeword may be
        # all-ones (i.e. a prefix of / extension of the all-ones control word).
        tables = [
            (1, 0, 0, 0, 0, 0, 0, 0),
            (5, 5, 0, 0, 0, 0, 0, 0),
            (4, 1, 1, 4, 0, 0, 0, 0),
            (9, 7, 5, 3, 1, 1, 1, 1),
            (1, 1, 1, 1, 1, 1, 1, 1),
            (100, 1, 0, 1, 0, 1, 0, 1),
        ]
        for max_code_len in (2, 3, 7):
            for freqs in tables:
                plan = optimal_code_lengths(freqs, max_code_len)
                if plan is None:
                    continue
                control, control_len = control_word(max_code_len)
                for symbol, (value, nbits) in canonical_code(plan.lengths, max_code_len).items():
                    # codeword is a prefix of the control word iff it is all-ones
                    self.assertNotEqual(value, (1 << nbits) - 1,
                                        f"all-ones data codeword for {freqs}")
                    # control word is a prefix of the codeword iff equal length
                    # and all-ones (lengths never exceed max_code_len)
                    if nbits == control_len:
                        self.assertNotEqual(value, control)

    def test_optimal_lengths_match_brute_force(self):
        import random

        rng = random.Random(20261201)
        checked = 0
        for _ in range(400):
            present = rng.sample(range(NUM_SYMBOLS), rng.randint(1, 5))
            freqs = [0] * NUM_SYMBOLS
            for s in present:
                freqs[s] = rng.randint(1, 12)
            max_code_len = rng.choice((2, 3, 4, 7))
            plan = optimal_code_lengths(tuple(freqs), max_code_len)
            reference = brute_force_best_plan(tuple(freqs), max_code_len)
            if reference is None:
                self.assertIsNone(plan)
                continue
            self.assertIsNotNone(plan)
            self.assertEqual(plan.cost_bits, reference[0])
            self.assertEqual(plan.data_bits, reference[1])
            self.assertEqual(plan.runs, reference[2])
            checked += 1
        self.assertGreater(checked, 300)  # make sure the loop really ran


# ---------------------------------------------------------------------------
# The run-saving trade-off called out by the specification
# ---------------------------------------------------------------------------

class RunSavingTradeoffTests(unittest.TestCase):
    def test_more_data_bits_but_one_run_saved(self):
        # Frequencies 4,1,1,4 for symbols 0..3.
        # Data-bit optimum is 19 bits via lengths (1,3,4,2) -> 5 runs.
        # The encoder must instead pick (1,3,3,3): 22 data bits but 3 runs,
        # total 22 + 3*6 = 40 bits < 19 + 5*6 = 49 bits.
        freqs = (4, 1, 1, 4, 0, 0, 0, 0)
        plan = optimal_code_lengths(freqs, max_code_len=7)
        self.assertEqual(plan.lengths, (1, 3, 3, 3, 0, 0, 0, 0))
        self.assertEqual(plan.data_bits, 22)
        self.assertEqual(plan.runs, 3)
        self.assertEqual(plan.cost_bits, 40)

        min_data = brute_force_min_data_bits(freqs, max_code_len=7)
        self.assertEqual(min_data, 19)  # data-bit optimum exists and is lower
        self.assertGreater(plan.data_bits, min_data)
        # The data-bit-optimal assignment really needs more runs.
        self.assertEqual(len(header_runs((1, 3, 4, 2, 0, 0, 0, 0))), 5)
        self.assertLess(plan.runs, 5)

        reference = brute_force_best_plan(freqs, max_code_len=7)
        self.assertEqual(plan.cost_bits, reference[0])
        self.assertEqual(reference[1], 22)  # cheapest total uses 22 data bits
        self.assertEqual(reference[2], 3)   # ... and exactly 3 runs
        self.assertEqual(reference[3], (1, 3, 3, 3, 0, 0, 0, 0))

    def test_tradeoff_visible_in_encoded_page(self):
        # The same trade-off at the page level: 8+2+2+8 symbols.
        segment = [0] * 4 + [1] + [2] + [3] * 4
        page = encode_page(segment, max_code_len=7)
        # 40 header+data bits + 7 control bits = 47 bits -> 6 bytes.
        self.assertEqual(len(page), 6)
        self.assertEqual(decode_page(page, max_code_len=7), segment)


# ---------------------------------------------------------------------------
# Ties between same-frequency symbols
# ---------------------------------------------------------------------------

class TieBreakTests(unittest.TestCase):
    def test_equal_frequency_tie_picks_smallest_length_table(self):
        # Symbols 0 and 3 both occur 4 times; the cheapest cost (40 bits) is
        # reached by both (1,3,3,3,0,0,0,0) and (3,3,3,1,0,0,0,0).
        # The lexicographically smaller table wins.
        freqs = (4, 1, 1, 4, 0, 0, 0, 0)
        plan = optimal_code_lengths(freqs, max_code_len=7)
        self.assertEqual(plan.lengths, (1, 3, 3, 3, 0, 0, 0, 0))

    def test_same_length_symbols_get_canonical_order(self):
        # Same frequency -> same length; codewords follow symbol number.
        plan = optimal_code_lengths((3, 3, 3, 0, 0, 0, 0, 0), max_code_len=7)
        lengths = plan.lengths
        self.assertEqual(lengths[0], lengths[1])
        self.assertEqual(lengths[1], lengths[2])
        codes = canonical_code(lengths, max_code_len=7)
        self.assertLess(codes[0][0], codes[1][0])
        self.assertLess(codes[1][0], codes[2][0])

    def test_deterministic_output(self):
        symbols = [0, 1, 2, 0, 1, 2, 0, 1, 2]
        first = encode_pages(symbols, max_symbols_per_page=4)
        second = encode_pages(list(symbols), max_symbols_per_page=4)
        self.assertEqual(first.pages, second.pages)
        self.assertEqual(first.total_bytes, second.total_bytes)


# ---------------------------------------------------------------------------
# Whole-stream optimisation and independent decodability
# ---------------------------------------------------------------------------

class StreamEncodingTests(unittest.TestCase):
    def assert_roundtrip(self, symbols, **kwargs):
        max_code_len = kwargs.get("max_code_len", MAX_CODE_LEN_LIMIT)
        result = encode_pages(symbols, **kwargs)
        self.assertEqual(result.total_bytes, sum(len(p) for p in result.pages))
        self.assertEqual(decode_pages(result.pages, max_code_len), list(symbols))
        # Every page decodes on its own, from a fresh header.
        for page, (start, end) in zip(result.pages, result.segments):
            self.assertEqual(decode_page(page, max_code_len), list(symbols[start:end]))
        return result

    def test_single_page(self):
        result = self.assert_roundtrip([0, 0, 0, 1, 1, 2])
        self.assertEqual(len(result.pages), 1)
        self.assertEqual(result.segments, [(0, 6)])

    def test_respects_max_symbols_per_page(self):
        symbols = [i % 3 for i in range(10)]
        result = self.assert_roundtrip(symbols, max_symbols_per_page=3)
        self.assertTrue(all(e - s <= 3 for s, e in result.segments))
        self.assertGreaterEqual(len(result.pages), 4)  # ceil(10/3)

    def test_respects_split_points(self):
        symbols = [0, 1, 0, 1, 2, 3, 2, 3]
        # The per-page cap forces boundaries exactly at the allowed points.
        result = self.assert_roundtrip(
            symbols, split_points={0, 4, 8}, max_symbols_per_page=4
        )
        self.assertEqual(result.segments, [(0, 4), (4, 8)])
        self.assertEqual(decode_page(result.pages[0]), [0, 1, 0, 1])
        self.assertEqual(decode_page(result.pages[1]), [2, 3, 2, 3])

    def test_split_points_are_allowed_not_required(self):
        # Split points only *permit* boundaries; a single page may win.
        symbols = [0, 1, 0, 1, 2, 3, 2, 3]
        result = self.assert_roundtrip(symbols, split_points={0, 4, 8})
        for start, end in result.segments:
            self.assertIn(start, {0, 4, 8})
            self.assertIn(end, {0, 4, 8})

    def test_split_points_zero_and_end_always_allowed(self):
        symbols = [5, 5, 5]
        result = self.assert_roundtrip(symbols, split_points=[])
        self.assertEqual(result.segments, [(0, 3)])

    def test_interleaved_symbols_and_split_points(self):
        # Alternating symbols force zero-length gaps in the middle of the
        # table; split points interleave with the symbol pattern.
        symbols = [0, 7] * 6  # symbols 0 and 7 interleaved
        result = self.assert_roundtrip(
            symbols, split_points={0, 3, 4, 7, 12}, max_symbols_per_page=5
        )
        for start, end in result.segments:
            self.assertIn(start, {0, 3, 4, 7, 12})
            self.assertIn(end, {0, 3, 4, 7, 12})
        # A page covering only symbols 0 and 7 has interior zero runs.
        plan = optimal_code_lengths((6, 0, 0, 0, 0, 0, 0, 6), max_code_len=7)
        values = [length for length, _ in header_runs(plan.lengths)]
        self.assertIn(0, values[1:-1])

    def test_all_eight_symbols(self):
        symbols = list(range(8)) * 3
        self.assert_roundtrip(symbols, max_symbols_per_page=8)

    def test_matches_brute_force_stream_optimum(self):
        cases = [
            ([0, 0, 1, 1, 2, 2, 3, 3], None, 8, 7),
            ([0, 1, 0, 1, 0, 1, 0, 1], {0, 2, 4, 6, 8}, 4, 7),
            ([3, 3, 3, 1, 1, 2, 2, 2, 2], None, 3, 7),
            ([0, 1, 2, 3, 4, 5, 6, 7], None, 8, 7),
            ([0, 1, 2, 0, 1, 2, 0], {0, 3, 7}, 4, 3),
            ([2, 2, 5, 5, 2, 5], None, 2, 2),
        ]
        for symbols, splits, max_per_page, max_code_len in cases:
            n = len(symbols)
            allowed = set(splits) if splits is not None else set(range(n + 1))
            allowed |= {0, n}
            reference = brute_force_best_stream(symbols, allowed, max_per_page, max_code_len)
            result = encode_pages(
                symbols,
                split_points=splits,
                max_symbols_per_page=max_per_page,
                max_code_len=max_code_len,
            )
            self.assertEqual(result.total_bytes, reference, msg=f"case {symbols}")
            self.assertEqual(decode_pages(result.pages, max_code_len), symbols)

    def test_total_includes_header_data_and_padding(self):
        symbols = [0, 0, 0, 1]
        result = encode_pages(symbols)
        plan = optimal_code_lengths((3, 1, 0, 0, 0, 0, 0, 0), 7)
        expected_bits = plan.header_bits + plan.data_bits + 7
        self.assertEqual(result.total_bytes, (expected_bits + 7) // 8)
        self.assertEqual(len(result.pages[0]) * 8 - expected_bits,
                         (8 - expected_bits % 8) % 8)  # only zero padding


# ---------------------------------------------------------------------------
# Boundaries
# ---------------------------------------------------------------------------

class BoundaryTests(unittest.TestCase):
    def test_empty_stream(self):
        result = encode_pages([])
        self.assertEqual(result.pages, [])
        self.assertEqual(result.total_bytes, 0)

    def test_single_symbol_stream(self):
        result = encode_pages([4])
        self.assertEqual(len(result.pages), 1)
        self.assertEqual(decode_pages(result.pages), [4])

    def test_one_symbol_per_page(self):
        symbols = [0, 1, 0, 1, 0]
        result = encode_pages(symbols, max_symbols_per_page=1)
        self.assertEqual(len(result.pages), 5)
        self.assertEqual(decode_pages(result.pages), symbols)

    def test_minimal_code_len_limit(self):
        # max_code_len=1: only a single distinct symbol per page is feasible
        # (lengths (1,) give Kraft 1/2 < 1; two symbols would need sum >= 1).
        result = encode_pages([2, 2, 2], max_code_len=1)
        self.assertEqual(decode_pages(result.pages, max_code_len=1), [2, 2, 2])
        # Two distinct symbols forced into one page cannot be encoded.
        with self.assertRaises(ValueError):
            encode_pages([1, 2], split_points=[], max_code_len=1)

    def test_code_len_limit_two(self):
        # Three distinct symbols fit (2,2,2 -> Kraft 3/4); four do not.
        result = encode_pages([0, 1, 2, 0, 1, 2], max_code_len=2, max_symbols_per_page=6)
        self.assertEqual(decode_pages(result.pages, max_code_len=2), [0, 1, 2, 0, 1, 2])
        # Four distinct symbols in a single forced page exceed the limit.
        with self.assertRaises(ValueError):
            encode_pages([0, 1, 2, 3], split_points=[], max_code_len=2)

    def test_max_code_len_limit(self):
        result = encode_pages(list(range(8)), max_code_len=7)
        self.assertEqual(decode_pages(result.pages, max_code_len=7), list(range(8)))

    def test_infeasible_partition_raises(self):
        # Split points forbid any boundary inside, but the cap is too small.
        with self.assertRaises(ValueError):
            encode_pages([0, 1, 2, 3, 4], split_points={0}, max_symbols_per_page=3)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            encode_pages([8])
        with self.assertRaises(ValueError):
            encode_pages([-1])
        with self.assertRaises(ValueError):
            encode_pages([0], max_code_len=0)
        with self.assertRaises(ValueError):
            encode_pages([0], max_code_len=8)
        with self.assertRaises(ValueError):
            encode_pages([0], max_symbols_per_page=0)
        with self.assertRaises(ValueError):
            encode_pages([0, 1], split_points={3})
        with self.assertRaises(ValueError):
            encode_page([])
        with self.assertRaises(ValueError):
            optimal_code_lengths((0,) * 8)


# ---------------------------------------------------------------------------
# Decoder robustness
# ---------------------------------------------------------------------------

class DecoderTests(unittest.TestCase):
    def test_rejects_nonzero_padding(self):
        page = bytearray(encode_page([0], max_code_len=7))
        page[-1] |= 0x01  # set a padding bit
        with self.assertRaises(ValueError):
            decode_page(bytes(page), max_code_len=7)

    def test_rejects_truncated_page(self):
        with self.assertRaises(ValueError):
            decode_page(b"", max_code_len=7)
        with self.assertRaises(ValueError):
            decode_page(b"\x20", max_code_len=7)  # header cut short

    def test_rejects_complete_code_leaving_no_control_room(self):
        # lengths (1,1,0,...): Kraft sum 1 -> the all-ones word is a data
        # codeword, so the control marker would be ambiguous.
        # header: run (1,2) -> 001 001, run (0,6) -> 000 101, then bits.
        bits = "001001" + "000101" + "0" + "1"  # two 1-bit codewords
        while len(bits) % 8:
            bits += "0"
        page = int(bits, 2).to_bytes(len(bits) // 8, "big")
        with self.assertRaises(ValueError):
            decode_page(page, max_code_len=7)


if __name__ == "__main__":
    unittest.main()
