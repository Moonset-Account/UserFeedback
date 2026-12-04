"""End-to-end synthetic scenarios: normal multi-block runs, boundary block
lengths, full termination, result serialization and API consistency.

All data is generated locally with deterministic exact rational bands.
"""

import json
import os
import sys
import unittest
from fractions import Fraction

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from block_decoder import BlockDecoder, Tapes, TokenTree, decode  # noqa: E402
from block_decoder.synthetic import complete_tree, deterministic_band  # noqa: E402
from support import E, F, assert_support_invariant, rich_tapes, zero_heavy_pair  # noqa: E402


class TestMultiBlockSyntheticRun(unittest.TestCase):
    def test_capped_multiblock_run_invariants(self):
        target, draft = zero_heavy_pair(max_depth=11)
        dec = BlockDecoder(target, draft, draft_len=2, terminator=E, tapes=rich_tapes())
        result = dec.run(max_tokens=10)

        # Cap is exact: never more than 10 emitted tokens.
        self.assertLessEqual(len(result.tokens), 10)
        self.assertTrue(len(result.tokens) > 0)
        if result.stop_reason == "max_tokens":
            self.assertEqual(len(result.tokens), 10)
        elif result.stop_reason == "terminator":
            self.assertEqual(result.tokens[-1], E)

        # Every emitted token has positive target mass at its prefix because
        # the synthetic bands are strictly interior (no u=0 tie atoms).
        assert_support_invariant(dec, result)

        # Cursor consumption exactly equals the number of recorded visits per
        # purpose, and no band is over-consumed.
        expected_cursors = {
            "draft": len(result.visits_for("draft_proposal")),
            "accept": len(result.visits_for("acceptance_check")),
            "correct": len(result.visits_for("residual_correction")),
            "bonus": len(result.visits_for("bonus_target")),
        }
        self.assertEqual(result.cursors, expected_cursors)
        for purpose, cursor in result.cursors.items():
            self.assertLessEqual(cursor, dec.tapes.by_purpose(purpose).length)

        # Every visited prefix is defined in the tree that was queried.
        for visit in result.visits:
            tree = target if visit.tree == target.name else draft
            self.assertTrue(
                tree.has_prefix(visit.prefix),
                msg=f"visit {visit} references missing prefix",
            )
            self.assertIsInstance(visit.prefix, tuple)
            self.assertTrue(all(isinstance(t, int) for t in visit.prefix))

        # Result is JSON-serializable (checkpoint/result interchange).
        blob = json.dumps(result.to_dict(), ensure_ascii=False)
        again = json.loads(blob)
        self.assertEqual(tuple(again["tokens"]), result.tokens)
        self.assertEqual(again["cursors"], result.cursors)

    def test_repeated_run_block_calls_chain_blocks(self):
        target, draft = zero_heavy_pair(max_depth=11)
        tapes = rich_tapes()
        dec = BlockDecoder(target, draft, draft_len=2, terminator=E, tapes=tapes)

        r1 = dec.run_block()
        self.assertEqual(r1.blocks, 1)
        n1 = len(r1.tokens)
        self.assertGreaterEqual(n1, 1)
        phase_after_first = dec.phase
        self.assertIn(phase_after_first, ("block_done", "terminated"))

        if dec.phase == "terminated":
            self.assertEqual(r1.stop_reason, "terminator")
            return

        r2 = dec.run_block()
        self.assertEqual(r2.blocks, 2)
        self.assertGreater(len(r2.tokens), n1)
        # Word order is the concatenation of both blocks' emitted tokens.
        self.assertEqual(len(dec.emitted), len(r2.tokens))
        self.assertEqual(dec.tokens, r2.tokens)
        # Visit/cursor accounting remains consistent across blocks.
        self.assertEqual(
            dec.cursors["draft"], len(dec.visits_for("draft_proposal"))
        )
        self.assertEqual(
            dec.cursors["accept"], len(dec.visits_for("acceptance_check"))
        )

    def test_run_without_cap_reaches_terminator_on_heavy_fixture(self):
        # Both trees strongly favour END at every node; the fixed seed-11
        # band's first draft draw proposes END and the identical
        # target/draft root law accepts it, so the run stops after one word.
        def heavy(prefix, token):
            return 10 if token == E else 1 + (len(prefix) + token) % 3

        target = complete_tree("target-heavy", 3, 6, heavy)
        draft = complete_tree("draft-heavy", 3, 6, heavy)
        tapes = Tapes(
            deterministic_band("draft", 64, seed=11),
            deterministic_band("accept", 64, seed=22),
            deterministic_band("correct", 32, seed=33),
            deterministic_band("bonus", 32, seed=44),
        )
        result = decode(target, draft, draft_len=2, terminator=E, tapes=tapes)
        self.assertEqual(result.stop_reason, "terminator")
        self.assertEqual(result.tokens[-1], E)
        self.assertEqual(result.tokens, (E,))
        self.assertEqual(result.cursors, {"draft": 1, "accept": 1, "correct": 0, "bonus": 0})


class TestBlockLengthBoundaries(unittest.TestCase):
    def test_large_block_length_full_pass_emits_k_plus_one(self):
        # Vocabulary {0,1}; terminator id 99 is outside every distribution,
        # so generation can never early-stop.  Uniform p == q => every draft
        # is accepted and exactly one target bonus follows the K drafts.
        target = complete_tree("u-t", 2, 12, lambda p, t: 1)
        draft = complete_tree("u-d", 2, 12, lambda p, t: 1)
        k = 8
        tapes = Tapes.synthetic(
            draft_count=32, accept_count=32, correct_count=8, bonus_count=8, seed=99
        )
        dec = BlockDecoder(target, draft, k, terminator=99, tapes=tapes)
        result = dec.run_block()
        self.assertEqual(len(result.tokens), k + 1)
        self.assertEqual(result.cursors, {"draft": k, "accept": k, "correct": 0, "bonus": 1})
        self.assertEqual(
            len(result.visits_for("draft_proposal")), k
        )
        self.assertEqual(len(result.visits_for("acceptance_check")), k)
        self.assertEqual(len(result.visits_for("bonus_target")), 1)
        self.assertEqual(len(result.visits_for("residual_correction")), 0)
        # The bonus prefix is exactly the K accepted draft words.
        bonus_visit = result.visits_for("bonus_target")[0]
        self.assertEqual(bonus_visit.prefix, result.tokens[:k])

    def test_block_length_one_rejection_path(self):
        from support import grid2_trees

        target, draft = grid2_trees()
        # ud=3/4 proposes B (zero target mass); any accept draw rejects;
        # the residual is END deterministically; correction terminates.
        tapes = Tapes.from_values(
            draft=[F(3, 4)], accept=[F(1, 4)], correct=[F(1, 4)], bonus=[]
        )
        result = decode(target, draft, 1, E, tapes)
        self.assertEqual(result.tokens, (E,))
        self.assertEqual(result.stop_reason, "terminator")
        self.assertEqual(result.cursors, {"draft": 1, "accept": 1, "correct": 1, "bonus": 0})


class TestApiConsistency(unittest.TestCase):
    def test_decode_matches_class_run(self):
        target, draft = zero_heavy_pair(max_depth=9)
        tapes_a = rich_tapes()
        tapes_b = rich_tapes()
        via_function = decode(target, draft, 2, E, tapes_a, max_tokens=6)
        via_class = BlockDecoder(target, draft, 2, E, tapes_b).run(max_tokens=6)
        self.assertEqual(via_function.tokens, via_class.tokens)
        self.assertEqual(via_function.visits, via_class.visits)
        self.assertEqual(via_function.cursors, via_class.cursors)

    def test_public_api_surface(self):
        import block_decoder as bd

        for name in (
            "TokenTree", "RationalTape", "Tapes", "BlockDecoder", "Checkpoint",
            "DecodeResult", "Visit", "decode", "verify_small_tree",
            "assert_distribution_matches", "exact_decoder_distribution",
            "target_autoregressive_distribution", "Fraction",
            "complete_tree", "paired_synthetic_trees",
        ):
            self.assertTrue(hasattr(bd, name), msg=f"missing public API {name}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
