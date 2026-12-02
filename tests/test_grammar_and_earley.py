"""Tests for the grammar DSL, UTF-8 byte compilation and Earley parser."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from constrained_decoding import (  # noqa: E402
    Grammar,
    Nonterminal,
    Production,
    Terminal,
    visible_prefix_text,
)
from constrained_decoding.earley import ByteEarley, compile_byte_grammar  # noqa: E402

from fixtures import HAN, NI_HAO, NI_HAO_HAN_HEAD, W1, W2, W3, g1, g2, g3, v1  # noqa: E402


class GrammarDslTests(unittest.TestCase):
    def test_explicit_and_dsl_grammars_equivalent(self):
        explicit = Grammar(
            start="S",
            productions=[
                Production("S", [Nonterminal("Hello"), Nonterminal("HanWord")]),
                Production("Hello", [Terminal("你好")]),
                Production(
                    "HanWord",
                    [Terminal("汉")],
                    # alternatives are separate productions below
                ),
                Production("HanWord", [Terminal("汉语")]),
                Production("HanWord", [Terminal("汉字")]),
            ],
        )
        dsl = g1()
        self.assertEqual(dsl.start, explicit.start)
        self.assertEqual(len(dsl.productions), len(explicit.productions))
        for a, b in zip(dsl.productions, explicit.productions):
            self.assertEqual(a.lhs, b.lhs)
            self.assertEqual(
                [(type(s).__name__, getattr(s, "text", getattr(s, "name", None))) for s in a.rhs],
                [(type(s).__name__, getattr(s, "text", getattr(s, "name", None))) for s in b.rhs],
            )

    def test_quoted_terminal_with_space_and_escapes(self):
        g = Grammar.from_string('S -> "hello world" | "tab\\there"', start="S")
        bg = compile_byte_grammar(g)
        rhs0 = bg.productions[0][1]
        self.assertEqual(bytes(sym for sym in rhs0 if isinstance(sym, int)), b"hello world")
        rhs1 = bg.productions[1][1]
        self.assertIn(0x09, [s for s in rhs1 if isinstance(s, int)])

    def test_epsilon_and_alternatives(self):
        g = Grammar.from_string('S -> "a" Opt\nOpt -> "" | "x"', start="S")
        earley = ByteEarley(compile_byte_grammar(g))
        self.assertTrue(earley.accepts(b"a"))
        self.assertTrue(earley.accepts(b"ax"))
        self.assertFalse(earley.accepts(b"b"))

    def test_undefined_nonterminal_rejected(self):
        with self.assertRaises(Exception):
            Grammar.from_string('S -> "a" Missing', start="S")

    def test_missing_start_production_rejected(self):
        with self.assertRaises(Exception):
            Grammar(start="Nope", productions=[Production("S", [Terminal("a")])])


class ByteCompilationTests(unittest.TestCase):
    def test_terminal_expands_to_utf8_chain(self):
        bg = compile_byte_grammar(g1())
        # Hello -> "你好" becomes the six exact UTF-8 bytes.
        hello_prod = next(p for p in bg.productions if p[0] == "Hello")
        self.assertEqual(tuple(hello_prod[1]), tuple(b"\xe4\xbd\xa0\xe5\xa5\xbd"))
        self.assertIn(0xE6, bg.byte_terminals)
        self.assertIn(0x89, bg.byte_terminals)


class EarleyRecognitionTests(unittest.TestCase):
    def setUp(self):
        self.earley = ByteEarley(compile_byte_grammar(g1()))
        self.earley2 = ByteEarley(compile_byte_grammar(g2()))

    def test_accepts_all_g1_sentences(self):
        for sentence in (W1, W2, W3):
            with self.subTest(sentence=sentence.hex()):
                self.assertTrue(self.earley.accepts(sentence))

    def test_rejects_unfinished_and_extra_bytes(self):
        self.assertFalse(self.earley.accepts(b"\xe4\xbd\xa0\xe5\xa5\xbd"))  # 你好, no Han
        self.assertFalse(self.earley.accepts(W1 + b"\x89"))  # stray extra byte
        self.assertFalse(self.earley.accepts(b"\xff"))  # illegal-in-utf8 byte, no terminal
        self.assertFalse(self.earley.accepts(b"hello"))  # wrong alphabet for G1

    def test_partial_multibyte_prefix_is_viable_not_complete(self):
        # In G1 the parser must first consume 你好, so the realistic split
        # character state is 你好 + first two bytes of 汉.
        mid = NI_HAO_HAN_HEAD  # 你好 + e6 b1
        analysis = self.earley.analyze(mid)
        self.assertFalse(analysis.accepts)
        self.assertTrue(analysis.viable)
        # The last byte 89 completes 汉 -> 你好汉.
        self.assertTrue(self.earley.accepts(mid + HAN[2:]))

        # A grammar whose start is directly 汉 also treats the bare head
        # two bytes as a viable (but not complete) prefix.
        han_earley = ByteEarley(compile_byte_grammar(g3()))
        head2 = HAN[:2]  # e6 b1
        head_analysis = han_earley.analyze(head2)
        self.assertFalse(head_analysis.accepts)
        self.assertTrue(head_analysis.viable)
        self.assertTrue(han_earley.accepts(head2 + HAN[2:]))

    def test_dead_prefix_not_viable(self):
        analysis = self.earley.analyze(b"\xff\xfe")
        self.assertFalse(analysis.accepts)
        self.assertFalse(analysis.viable)

    def test_g2_prefix_viability(self):
        self.assertTrue(self.earley2.viable(b"hello "))
        self.assertFalse(self.earley2.accepts(b"hello "))
        self.assertTrue(self.earley2.accepts(b"hello world"))

    def test_right_and_left_recursive_grammars(self):
        from constrained_decoding.earley import ByteEarley

        right = Grammar.from_string('S -> "a" S | "a"', start="S")
        e_right = ByteEarley(compile_byte_grammar(right))
        for k in range(1, 6):
            self.assertTrue(e_right.accepts(b"a" * k), k)
        self.assertFalse(e_right.accepts(b"aaab"))

        left = Grammar.from_string('S -> S "a" | "a"', start="S")
        e_left = ByteEarley(compile_byte_grammar(left))
        for k in range(1, 6):
            self.assertTrue(e_left.accepts(b"a" * k), k)


class IncrementalAnalysisTests(unittest.TestCase):
    """The oracle's prefix-reusing incremental charts must match fresh Earley."""

    def test_chain_prefixes_match_from_scratch(self):
        from constrained_decoding import Decoder, Vocabulary

        grammar = Grammar.from_string('S -> "a" | "a" S', start="S")
        fresh = ByteEarley(compile_byte_grammar(grammar))
        decoder = Decoder(grammar, Vocabulary([b"a"]), eos_id=1, max_output_bytes=40)
        for k in range(0, 41):
            data = b"a" * k
            incremental = decoder.analyze(data)
            from_scratch = fresh.analyze(data)
            self.assertEqual(incremental.accepts, from_scratch.accepts, k)
            self.assertEqual(incremental.viable, from_scratch.viable, k)
            self.assertEqual(incremental.charts, from_scratch.charts, k)

    def test_branching_prefixes_match_from_scratch(self):
        from constrained_decoding import Decoder

        fresh = ByteEarley(compile_byte_grammar(g1()))
        decoder = Decoder(g1(), v1(), eos_id=99, max_output_bytes=12)
        prefixes = [
            b"",
            b"\xe4",
            b"\xe4\xbd",
            NI_HAO,
            NI_HAO + b"\xe6",
            NI_HAO_HAN_HEAD,
            W1,
            W1 + b"\xe8\xaf\xad",
            b"\xff",
        ]
        for data in prefixes:
            inc = decoder.analyze(data)
            ref = fresh.analyze(data)
            self.assertEqual(inc.accepts, ref.accepts, data.hex())
            self.assertEqual(inc.viable, ref.viable, data.hex())
            self.assertEqual(inc.charts, ref.charts, data.hex())


class VisibleTextTests(unittest.TestCase):
    def test_complete_and_split_characters(self):
        self.assertEqual(visible_prefix_text(HAN), "汉")
        # Two bytes of the three-byte 汉: no complete character at the end.
        self.assertEqual(visible_prefix_text(HAN[:2]), "")
        # Full 汉 followed by the first two bytes of another 汉: visible "汉".
        self.assertEqual(visible_prefix_text(HAN + HAN[:2]), "汉")
        self.assertEqual(visible_prefix_text(W1), "你好汉")

    def test_ascii_and_invalid_bytes(self):
        self.assertEqual(visible_prefix_text(b"hello"), "hello")
        self.assertEqual(visible_prefix_text(b"ab\xff"), "ab")
        self.assertEqual(visible_prefix_text(b"\x80\x81"), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
