"""The two verification scenarios called out in the task.

Scenario A -- "same visible text but different remaining byte budgets",
realized with the split-Han-character vocabulary:

* beam A consumes one full ``汉`` token (3 bytes) -> visible text ``汉``,
  3 bytes of budget remain under a 6-byte cap;
* beam B consumes full ``汉`` plus the first two bytes of another ``汉``
  (5 bytes) -> the trailing fragment is not a complete character, so the
  streaming visible text is still ``汉``, but only 1 byte remains.

The masks differ because budget *and* parse frontier differ; a companion
test isolates budget as the only difference by evaluating the same bytes
under two decoders with different caps.

Scenario B -- "a residual fragment the grammar can complete but the
vocabulary cannot assemble": ``b"hello "`` is a valid prefix of the unique
grammar sentence ``"hello world"``, but the fixed vocab has no token
sequence spelling the remaining ``world`` (only ``b"wor"`` plus an
overshooting ``b"ldx"`` / ``b"world!"``).  The mask must be empty and EOS
must be unavailable; adding the missing ``b"ld"`` fragment flips the residual
to feasible.
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from constrained_decoding import enumerate_completions  # noqa: E402

from fixtures import (  # noqa: E402
    HAN,
    HELLO_SPACE,
    decoder2,
    decoder3,
    g2,
    v2,
)


class SameVisibleTextDifferentBudgetBeamsTests(unittest.TestCase):
    def setUp(self):
        # 6-byte cap: exactly enough for two complete 汉 characters.
        self.decoder = decoder3(max_output_bytes=6, eos_id=100)
        self.root = self.decoder.root

    def test_two_beams_same_visible_text_distinct_remaining_budget(self):
        # Beam A: [full 汉] -> 汉 (complete sentence, 3 bytes used).
        beam_a = self.root.fork(0)
        # Beam B: [full 汉, head-two-bytes of 汉] -> still visibly "汉",
        # but 5 bytes used and the parser is mid-character.
        beam_b = beam_a.fork(1)

        # --- the defining setup: identical visible text ... ---
        self.assertEqual(beam_a.visible_text, "汉")
        self.assertEqual(beam_b.visible_text, "汉")
        self.assertEqual(beam_a.strict_text, "汉")
        # beam B cannot be strict-decoded (ends on a truncated sequence).
        with self.assertRaises(UnicodeDecodeError):
            beam_b.strict_text

        # --- ... but different consumed / remaining byte budgets ---
        self.assertEqual(beam_a.bytes_used, 3)
        self.assertEqual(beam_b.bytes_used, 5)
        self.assertEqual(beam_a.remaining_bytes, 3)
        self.assertEqual(beam_b.remaining_bytes, 1)
        self.assertNotEqual(beam_a.remaining_bytes, beam_b.remaining_bytes)

        # --- EOS semantics follow completeness, not visible text ---
        self.assertTrue(beam_a.allowed().eos_allowed)   # 汉 is a full S
        self.assertFalse(beam_b.allowed().eos_allowed)  # mid second 汉

        # --- the returned masks are exactly the budget-feasible moves ---
        # Beam A may: emit EOS; append full 汉 (id 0 -> 汉汉, 6 bytes);
        # append the 2-byte head (id 1) followed by the 1-byte tail.
        self.assertEqual(beam_a.allowed().token_ids, (0, 1))
        # Beam B has only 1 byte left and needs the missing final 89:
        # only the tail token id 2 fits and completes 汉汉.
        self.assertEqual(beam_b.allowed().token_ids, (2,))

    def test_budget_is_the_only_difference_two_decoder_configs(self):
        """Same bytes / same visible text, two caps -> different masks."""
        prefix = HAN  # exactly 汉, 3 bytes
        tight = decoder3(max_output_bytes=4, eos_id=100).state_from_bytes(prefix)
        loose = decoder3(max_output_bytes=8, eos_id=100).state_from_bytes(prefix)

        self.assertEqual(tight.visible_text, loose.visible_text, "汉")
        self.assertEqual(tight.data, loose.data)
        self.assertEqual(tight.remaining_bytes, 1)
        self.assertEqual(loose.remaining_bytes, 5)

        # The prefix itself is complete under either budget, so EOS is legal
        # in both (EOS carries no output bytes).
        self.assertTrue(tight.allowed().eos_allowed)
        self.assertTrue(loose.allowed().eos_allowed)

        # Tight cap leaves 1 byte: no vocabulary path can add the 3 bytes
        # needed for 汉汉 (the split route needs 2+1 = 3 as well).
        self.assertEqual(tight.allowed().token_ids, ())
        # Loose cap leaves 5 bytes: full-汉 token (3) or head+tail (2+1).
        self.assertEqual(loose.allowed().token_ids, (0, 1))

    def test_budget_boundary_at_exact_completion_length(self):
        """A completion fitting exactly the cap is allowed; one byte over is not."""
        d6 = decoder3(max_output_bytes=6, eos_id=100)
        han = d6.state_from_bytes(HAN)
        # Appending id 0 yields exactly 汉汉 = 6 bytes: allowed.
        self.assertIn(0, han.allowed().token_ids)

        d5 = decoder3(max_output_bytes=5, eos_id=100)
        han5 = d5.state_from_bytes(HAN)
        # Cap 5: full-汉 (3) would reach 6 > 5; head (2) reaches 5 but still
        # needs the tail byte -> no completion; tail alone is a stray byte.
        self.assertEqual(han5.allowed().token_ids, ())
        self.assertTrue(han5.allowed().eos_allowed)  # 汉 itself is complete


class GrammarCompletableButVocabCannotAssembleTests(unittest.TestCase):
    def setUp(self):
        self.dead = decoder2(max_output_bytes=32, eos_id=200, ok=False)
        self.ok = decoder2(max_output_bytes=32, eos_id=200, ok=True)
        self.residual = HELLO_SPACE  # b"hello "

    def test_grammar_accepts_the_residual_as_a_valid_prefix(self):
        analysis = self.dead.analyze(self.residual)
        self.assertFalse(analysis.accepts)       # not yet the whole sentence
        self.assertTrue(analysis.viable)        # grammar can finish it
        self.assertTrue(self.dead.engine.accepts(b"hello world"))

    def test_vocabulary_cannot_spell_the_required_suffix(self):
        state = self.dead.state_from_bytes(self.residual)
        allowed = state.allowed()
        # No next token leads to a vocab-assemblable grammar completion.
        self.assertEqual(allowed.token_ids, ())
        self.assertFalse(allowed.eos_allowed)
        self.assertEqual(len(allowed), 0)
        # No completion sequence exists from the residual either.
        self.assertEqual(enumerate_completions(state), [])

    def test_root_mask_is_empty_when_sentence_is_unassemblable(self):
        # Defensive outcome: with this fixed vocab the unique grammar sentence
        # cannot be assembled at all, so the gateway receives an empty mask
        # at step 0 rather than tokens that later dead-end.
        self.assertEqual(self.dead.root.allowed().token_ids, ())
        self.assertFalse(self.dead.root.allowed().eos_allowed)

    def test_positive_control_adding_missing_fragment_opens_completion(self):
        state = self.ok.state_from_bytes(self.residual)
        allowed = state.allowed()
        # id 1 is b"wor"; id 4 (added) is b"ld".
        self.assertEqual(allowed.token_ids, (1,))
        completions = enumerate_completions(state)
        self.assertTrue(completions)
        self.assertIn((1, 4), [c.token_ids for c in completions])
        target = next(c for c in completions if c.token_ids == (1, 4))
        self.assertEqual(target.data, b"hello world")
        self.assertEqual(target.text, "hello world")

    def test_functional_api_reports_dead_residual(self):
        from constrained_decoding import allowed_tokens, Vocabulary

        mask = allowed_tokens(
            g2(),
            Vocabulary([b"hello ", b"wor", b"ldx", b"world!"]),
            self.residual,
            eos_id=200,
            max_output_bytes=32,
        )
        self.assertEqual(mask.token_ids, ())
        self.assertFalse(mask.eos_allowed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
