"""Step-by-step allowed-token masks for the Chinese boundary fixture G1.

Every expected id tuple here was derived by hand from the UTF-8 byte chains
and independently checked against the engine; see tests/fixtures.py for the
byte-level meaning of each token id.
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from constrained_decoding import AllowedTokens, Decoder, allowed_tokens  # noqa: E402

from fixtures import (  # noqa: E402
    HAN,
    NI_HAO,
    NI_HAO_HAN_HEAD,
    W1,
    W2,
    W3,
    decoder1,
    g1,
    v1,
)

EOS = 99


class G1MaskWalkTests(unittest.TestCase):
    def setUp(self):
        self.d = decoder1(max_output_bytes=12, eos_id=EOS)
        self.root = self.d.root

    def assertIds(self, state, ids, eos=False):
        allowed = state.allowed()
        self.assertEqual(allowed.token_ids, tuple(ids), msg=f"at {state.data!r}")
        self.assertEqual(allowed.eos_allowed, eos, msg=f"EOS at {state.data!r}")
        self.assertEqual(allowed.eos_id, EOS)

    def test_root_only_the_first_byte_fragment_of_you(self):
        # Every G1 sentence starts with 你 (id 0); any other vocab fragment
        # is not a prefix of a sentence and cannot lead anywhere.
        self.assertIds(self.root, [0], eos=False)

    def test_after_you_choices_are_hao_or_first_byte_of_hao(self):
        s_ni = self.root.fork(0)  # 你
        self.assertEqual(s_ni.visible_text, "你")
        # id 1 = full 好; id 9 = lone first byte E5 of 好 (split terminal).
        self.assertIds(s_ni, [1, 9], eos=False)

    def test_split_hao_then_cross_boundary_token(self):
        s_ni_e5 = self.root.fork(0).fork(9)  # 你 + E5 (mid-好)
        self.assertEqual(s_ni_e5.data, b"\xe4\xbd\xa0\xe5")
        # Only id 8 starts with the missing A5 BD and additionally carries
        # the first two bytes of 汉 -- crossing terminal AND node boundary.
        self.assertIds(s_ni_e5, [8], eos=False)
        s_cross = s_ni_e5.fork(8)  # 你 + E5 A5 BD E6 B1
        self.assertEqual(s_cross.data, b"\xe4\xbd\xa0\xe5\xa5\xbd\xe6\xb1")
        self.assertIds(s_cross, [6], eos=False)  # final 89 of 汉

    def test_after_nihao_choices_are_full_han_or_split_head(self):
        s_nihao = self.root.fork(0).fork(1)  # 你好 (complete Hello node)
        self.assertEqual(s_nihao.data, NI_HAO)
        self.assertIds(s_nihao, [2, 5], eos=False)  # full 汉 or E6 B1 head
        # 你好 alone is not a complete S (HanWord still required).
        self.assertFalse(s_nihao.is_complete)

    def test_split_han_path_needs_final_tail_byte(self):
        s_mid = self.root.fork(0).fork(1).fork(5)  # 你好 + E6 B1
        self.assertEqual(s_mid.data, NI_HAO_HAN_HEAD)
        self.assertEqual(s_mid.visible_text, "你好")  # trailing partial char hidden
        self.assertIds(s_mid, [6], eos=False)

    def test_complete_short_sentence_offers_eos_and_longer_hanwords(self):
        s_w1 = self.root.fork(0).fork(1).fork(2)  # 你好汉
        self.assertEqual(s_w1.data, W1)
        self.assertTrue(s_w1.is_complete)
        # EOS is legal exactly here; ids 3/4 extend to 你好汉语 / 你好汉字
        # with the remaining 3 bytes of the 12-byte budget.
        self.assertIds(s_w1, [3, 4], eos=True)
        allowed = s_w1.allowed()
        self.assertIn(EOS, allowed.all_ids)
        self.assertEqual(len(allowed), 3)  # two byte tokens + EOS
        self.assertTrue(bool(allowed))

    def test_extended_sentences_are_complete_with_only_eos(self):
        s_w2 = self.root.fork(0).fork(1).fork(2).fork(3)
        self.assertEqual(s_w2.data, W2)
        self.assertTrue(s_w2.is_complete)
        self.assertEqual(s_w2.allowed().token_ids, ())
        self.assertTrue(s_w2.allowed().eos_allowed)
        s_w3 = self.root.fork(0).fork(1).fork(2).fork(4)
        self.assertEqual(s_w3.data, W3)
        self.assertEqual(s_w3.allowed().token_ids, ())
        self.assertTrue(s_w3.allowed().eos_allowed)

    def test_mask_alignment_and_membership(self):
        s_w1 = self.root.fork(0).fork(1).fork(2)
        mask = s_w1.vocab_mask()
        self.assertEqual(len(mask), len(self.d.vocab.ids))
        # ids 3 and 4 are the only allowed byte ids.
        self.assertEqual([i for i, ok in enumerate(mask) if ok], [3, 4])
        allowed = s_w1.allowed()
        self.assertIn(3, allowed)
        self.assertIn(4, allowed)
        self.assertNotIn(0, allowed)
        self.assertIn(EOS, allowed)
        self.assertNotIn(1, allowed)
        # mask_for_ids over an arbitrary model id range including EOS.
        arbitrary = allowed.mask_for_ids([0, 3, 4, EOS, 777])
        self.assertEqual(arbitrary, [False, True, True, True, False])


class FunctionalApiTests(unittest.TestCase):
    def test_allowed_tokens_function_matches_decoder_state(self):
        mask = allowed_tokens(
            g1(), v1(), W1, eos_id=EOS, max_output_bytes=12
        )
        self.assertIsInstance(mask, AllowedTokens)
        self.assertEqual(mask.token_ids, (3, 4))
        self.assertTrue(mask.eos_allowed)

    def test_arbitrary_invalid_utf8_fragment_is_never_allowed(self):
        # A vocab consisting only of a byte that occurs in no terminal chain.
        from constrained_decoding import Vocabulary

        d = Decoder(g1(), Vocabulary([b"\xff"]), eos_id=EOS, max_output_bytes=8)
        self.assertEqual(d.root.allowed().token_ids, ())
        self.assertFalse(d.root.allowed().eos_allowed)

    def test_eos_id_must_be_independent(self):
        with self.assertRaises(ValueError):
            Decoder(g1(), v1(), eos_id=0, max_output_bytes=12)

    def test_budget_zero_root_with_nonempty_grammar(self):
        d = decoder1(max_output_bytes=0)
        self.assertEqual(d.root.allowed().token_ids, ())
        self.assertFalse(d.root.allowed().eos_allowed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
