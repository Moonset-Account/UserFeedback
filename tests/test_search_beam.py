"""Completion enumeration and the deterministic forkable beam search."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from constrained_decoding import beam_search, enumerate_completions  # noqa: E402

from fixtures import W1, W2, W3, decoder1, decoder3  # noqa: E402


class EnumerateCompletionsTests(unittest.TestCase):
    def setUp(self):
        self.d = decoder1(max_output_bytes=12, eos_id=99)

    def test_finds_all_segmentations_including_cross_boundary(self):
        completions = enumerate_completions(self.d.root)
        paths = {c.token_ids for c in completions}

        # Short sentence 你好汉 via three different tokenizations.
        self.assertIn((0, 1, 2), paths)          # full chars
        self.assertIn((0, 1, 5, 6), paths)       # split 汉 into head+tail
        self.assertIn((0, 9, 8, 6), paths)        # split 好 + cross node token

        # Longer sentences reached by extending the complete W1 prefix.
        self.assertIn((0, 1, 2, 3), paths)        # 你好汉语
        self.assertIn((0, 1, 2, 4), paths)        # 你好汉字
        self.assertIn((0, 1, 5, 6, 3), paths)    # split route to 汉语
        self.assertIn((0, 9, 8, 6, 4), paths)     # cross route to 汉字

        # Every reported completion is a real accepted sentence within budget.
        for comp in completions:
            self.assertTrue(self.d.analyze(comp.data).accepts, comp)
            self.assertLessEqual(comp.bytes_used, 12)
            self.assertEqual(comp.text.encode("utf-8"), comp.data)
            for tid in comp.token_ids:
                self.assertIn(tid, self.d.vocab.id_set)

        # The three W1 segmentations all decode to the same visible sentence.
        w1_comps = [c for c in completions if c.data == W1]
        self.assertEqual({c.text for c in w1_comps}, {"你好汉"})
        self.assertGreaterEqual(len(w1_comps), 3)
        # W2 / W3 byte strings appear exactly.
        self.assertIn(W2, {c.data for c in completions})
        self.assertIn(W3, {c.data for c in completions})

    def test_limit_stops_early(self):
        completions = enumerate_completions(self.d.root, limit=2)
        self.assertEqual(len(completions), 2)

    def test_enumeration_from_resumed_state_reports_suffix_path(self):
        from fixtures import NI_HAO

        state = self.d.state_from_bytes(NI_HAO)
        completions = enumerate_completions(state)
        paths = {c.token_ids for c in completions}
        # Paths are relative to the resumed prefix.
        self.assertIn((2,), paths)       # append full 汉 -> 你好汉
        self.assertIn((5, 6), paths)     # split 汉
        self.assertTrue(all(c.data.startswith(NI_HAO) for c in completions))


class BeamSearchTests(unittest.TestCase):
    def test_beam_search_finds_both_tokenizations_of_same_visible_text(self):
        d3 = decoder3(max_output_bytes=6, eos_id=100)
        result = beam_search(d3, beam_width=8)
        completed_paths = {tuple(b.path) for b in result.completed}

        # The one-token and two-token spellings of the visible text 汉 both
        # close via EOS: these are the two beams with identical visible text.
        self.assertIn((0,), completed_paths)        # [汉]
        self.assertIn((1, 2), completed_paths)      # [汉-head2, 汉-tail1]
        # And the two segmentations of 汉汉.
        self.assertIn((0, 0), completed_paths)
        self.assertIn((0, 1, 2), completed_paths)
        self.assertIn((1, 2, 0), completed_paths)
        self.assertIn((1, 2, 1, 2), completed_paths)

        # Every completed beam is at a grammar-complete state within budget.
        for beam in result.completed:
            self.assertTrue(beam.is_complete)
            self.assertLessEqual(beam.state.bytes_used, 6)
        texts = result.completed_texts()
        self.assertIn("汉", texts)
        self.assertIn("汉汉", texts)

    def test_score_hook_steers_beam_truncation(self):
        d3 = decoder3(max_output_bytes=6, eos_id=100)

        def score(state, token_id):
            # Prefer shorter fragments (higher score for fewer bytes).
            return -float(len(d3.vocab.get(token_id).data))

        result = beam_search(d3, beam_width=1, score_fn=score)
        paths = {tuple(b.path) for b in result.completed}
        # At the root the score prefers id 1 (2 bytes, -2) over id 0 (3 bytes,
        # -3); width 1 keeps only the split branch -> completed (1,2).
        self.assertIn((1, 2), paths)
        self.assertNotIn((0,), paths)

    def test_beam_width_and_max_steps(self):
        d1 = decoder1(max_output_bytes=12, eos_id=99)
        result = beam_search(d1, beam_width=2, max_steps=2)
        # With max_steps=2 only root expansion and one more level happen;
        # completed EOS beams at depth 1 (none for G1 root->0 is 你 only).
        self.assertIsInstance(result.completed, list)
        self.assertLessEqual(len(result.active), 2)

    def test_beam_search_reuses_cached_prefix_states(self):
        d1 = decoder1(max_output_bytes=12, eos_id=99)
        beam_search(d1, beam_width=8)
        # Re-running from the same root reuses the singleton root and the
        # per-node child cache.
        root = d1.root
        self.assertIs(root.fork(0), root.fork(0))
        self.assertIs(root.fork(0).fork(1), root.fork(0).fork(1))

    def test_invalid_beam_width(self):
        d3 = decoder3()
        with self.assertRaises(ValueError):
            beam_search(d3, beam_width=0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
