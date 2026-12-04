"""Per-row symbol->interval and integer-code reverse lookup interfaces."""

import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TESTS = os.path.dirname(os.path.abspath(__file__))
for _p in (_TESTS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from freqcompiler import (  # noqa: E402
    Interval,
    UnrepresentableError,
    compile_row,
    interval_to_symbol,
    symbol_to_interval,
)


class TestSymbolToInterval(unittest.TestCase):
    def test_known_hand_computed_row(self):
        # counts (1,1,1), N=5 -> lex-min frequencies (1,2,2).
        row = compile_row({"a": 1, "b": 1, "c": 1}, ["a", "b", "c"], 5)
        self.assertEqual(row.frequencies, (1, 2, 2))
        self.assertEqual(row.total, 5)
        self.assertEqual(row.cumulative, (0, 1, 3))
        self.assertEqual(row.boundaries, (0, 1, 3, 5))

        self.assertEqual(row.interval("a"), Interval("a", 0, 1))
        self.assertEqual(row.interval("b"), Interval("b", 1, 3))
        self.assertEqual(row.interval("c"), Interval("c", 3, 5))
        self.assertEqual(row.symbol_to_interval("b"), (1, 3))
        self.assertEqual(row.cumulative_of("c"), 3)
        self.assertEqual(row.frequency_of("b"), 2)
        self.assertTrue(row.interval("b").contains(2))
        self.assertFalse(row.interval("b").contains(3))  # half-open end

        # Functional forms.
        self.assertEqual(symbol_to_interval(row, "a").start, 0)
        self.assertEqual(interval_to_symbol(row, 4), "c")

    def test_intervals_tile_the_whole_budget(self):
        row = compile_row(
            {"alpha": 5, "beta": 2, "gamma": 0},
            ["alpha", "beta", "gamma"],
            12,
        )
        ivs = list(row.iter_intervals())
        self.assertEqual([iv.start for iv in ivs], list(row.cumulative))
        # Contiguous tiling [0, N): end of each == start of next, last end N.
        for cur, nxt in zip(ivs, ivs[1:]):
            self.assertEqual(cur.end, nxt.start)
        self.assertEqual(ivs[-1].end, row.total)
        self.assertEqual(sum(iv.length for iv in ivs), row.total)
        self.assertEqual(set(row.interval_map()), {"alpha", "beta", "gamma"})

    def test_zero_frequency_token_has_empty_interval(self):
        # vocab x (unseen), a, b; merged counts a=1,b=1,N=4 -> (0,2,2).
        row = compile_row({"a": 1, "b": 1}, ["x", "a", "b"], 4)
        self.assertEqual(row.frequencies, (0, 2, 2))
        self.assertEqual(row.interval("x"), Interval("x", 0, 0))
        self.assertEqual(row.interval("x").length, 0)
        self.assertEqual(row.interval("a"), Interval("a", 0, 2))
        self.assertEqual(row.interval("b"), Interval("b", 2, 4))

    def test_disabled_symbol_is_zero_and_absent_from_reverse_table(self):
        row = compile_row(
            {"a": 2, "b": 1}, ["a", "b", "dead"], 6, disabled=["dead"]
        )
        self.assertEqual(row.frequencies, (4, 2, 0))
        self.assertEqual(row.interval("dead"), Interval("dead", 6, 6))
        self.assertEqual(row.reverse_table(), ("a",) * 4 + ("b",) * 2)
        self.assertNotIn("dead", row.reverse_table())
        self.assertEqual(row.disabled, frozenset({"dead"}))

    def test_appeared_but_disabled_is_unrepresentable(self):
        with self.assertRaises(UnrepresentableError):
            compile_row({"a": 1, "b": 1}, ["a", "b"], 4, disabled=["a"])


class TestReverseLookup(unittest.TestCase):
    def test_lookup_every_integer_code(self):
        row = compile_row({"a": 1, "b": 1, "c": 1}, ["a", "b", "c"], 5)
        expected = ["a", "b", "b", "c", "c"]
        self.assertEqual([row.symbol_at(p) for p in range(5)], expected)
        self.assertEqual(row.reverse_table(), tuple(expected))
        # Aliases all point at the same interface.
        for alias in (row.lookup, row.reverse_lookup, row.interval_to_symbol, row.decode):
            self.assertEqual(alias(2), "b")

    def test_boundary_codes_belong_to_interval_starting_there(self):
        row = compile_row({"a": 1, "b": 1}, ["x", "a", "b"], 4)
        # boundaries = (0, 0, 2, 4); code 0 starts the first NON-empty cell (a).
        self.assertEqual(row.symbol_at(0), "a")
        self.assertEqual(row.symbol_at(1), "a")
        self.assertEqual(row.symbol_at(2), "b")
        self.assertEqual(row.symbol_at(3), "b")

    def test_lookup_out_of_range_raises(self):
        row = compile_row({"a": 1}, ["a", "b"], 3)
        for bad in (-1, 3, 100):
            with self.subTest(position=bad):
                with self.assertRaises(IndexError):
                    row.symbol_at(bad)

    def test_unknown_symbol_raises_keyerror(self):
        row = compile_row({"a": 1}, ["a", "b"], 3)
        with self.assertRaises(KeyError):
            row.interval("not-in-vocab")
        with self.assertRaises(KeyError):
            row.cumulative_of("not-in-vocab")

    def test_encoder_arguments(self):
        row = compile_row({"a": 2, "b": 1}, ["a", "b"], 7)
        cum, freq, total = row.encoder_arguments()
        self.assertEqual((cum, freq, total), (row.cumulative, row.frequencies, 7))
        # The encoder can reconstruct every boundary from cum + freq.
        rebuilt = list(cum) + [cum[-1] + freq[-1]]
        self.assertEqual(tuple(rebuilt), row.boundaries)


class TestIntegerSymbols(unittest.TestCase):
    def test_numeric_vocab_round_trip(self):
        vocab = [10, 20, 30]
        row = compile_row({10: 3, 30: 1}, vocab, 8)
        self.assertEqual(row.vocab, (10, 20, 30))
        self.assertEqual(row.interval(10).start, 0)
        self.assertEqual(set(row.reverse_table()), {10, 30})
        self.assertNotIn(20, row.reverse_table())
        self.assertEqual(row.symbol_at(0), 10)
        self.assertEqual(row.symbol_at(row.total - 1), 30)


if __name__ == "__main__":
    unittest.main(verbosity=2)
