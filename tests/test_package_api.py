"""Package import and public-API surface smoke tests."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

import constrained_decoding as cd  # noqa: E402


class PublicApiSmokeTests(unittest.TestCase):
    def test_public_names_exported(self):
        for name in (
            "Grammar",
            "Production",
            "Terminal",
            "Nonterminal",
            "Vocabulary",
            "Token",
            "Decoder",
            "DecodeState",
            "Session",
            "AllowedTokens",
            "allowed_tokens",
            "enumerate_completions",
            "beam_search",
            "Completion",
            "Beam",
            "BeamResult",
            "visible_prefix_text",
        ):
            self.assertTrue(hasattr(cd, name), f"missing public API {name}")

    def test_end_to_end_quickstart_style(self):
        grammar = cd.Grammar.from_string(
            'S -> "你好" | "你好世界"',
            start="S",
        )
        vocab = cd.Vocabulary([
            "你好".encode("utf-8"),
            "世界".encode("utf-8"),
        ])
        decoder = cd.Decoder(grammar, vocab, eos_id=7, max_output_bytes=12)

        first = decoder.root.allowed()
        # Root can only start with the 你好 fragment (id 0).
        self.assertEqual(first.token_ids, (0,))
        self.assertFalse(first.eos_allowed)

        after_nihao = decoder.root.fork(0).allowed()
        # 你好 is itself a complete sentence (EOS) and can be extended by 世界.
        self.assertEqual(after_nihao.token_ids, (1,))
        self.assertTrue(after_nihao.eos_allowed)

        comps = cd.enumerate_completions(decoder.root)
        paths = {c.token_ids for c in comps}
        self.assertIn((0,), paths)       # 你好
        self.assertIn((0, 1), paths)     # 你好世界
        self.assertEqual({c.text for c in comps}, {"你好", "你好世界"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
