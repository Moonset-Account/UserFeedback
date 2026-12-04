"""Checkpoint save/restore after arbitrary decisions, JSON file round-trip,
and interleaved use of independent tape bands."""

import json
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from block_decoder import BlockDecoder  # noqa: E402
from block_decoder.decoder import (  # noqa: E402
    PHASE_IDLE,
    PHASE_PENDING_CORRECT,
    PHASE_PENDING_VERIFY,
    PHASE_TERMINATED,
)
from support import B, E, F, rich_tapes, zero_heavy_pair  # noqa: E402


def fresh_decoder(max_depth=10):
    target, draft = zero_heavy_pair(max_depth=max_depth)
    return BlockDecoder(target, draft, draft_len=2, terminator=E, tapes=rich_tapes())


def drive_reference(max_tokens=7):
    dec = fresh_decoder()
    result = dec.run(max_tokens=max_tokens)
    return dec, result


def drive_with_checkpoints(max_tokens=7):
    """Mirror BlockDecoder.run's loop but snapshot after every decision."""
    dec = fresh_decoder()
    checkpoints = []
    while True:
        if dec.phase == PHASE_TERMINATED:
            break
        if len(dec.emitted) >= max_tokens:
            dec.stop_reason = "max_tokens"
            break
        if dec.phase in (PHASE_IDLE, "block_done"):
            dec.start_block()
        if dec.phase == PHASE_TERMINATED:
            break
        dec.step()
        checkpoints.append(dec.snapshot())
    return dec, checkpoints


class TestCheckpointEquivalence(unittest.TestCase):
    def test_every_checkpoint_replays_to_same_final_result(self):
        ref_dec, ref_result = drive_reference(max_tokens=7)
        driven, checkpoints = drive_with_checkpoints(max_tokens=7)

        # The instrumented driver itself must follow the reference path.
        self.assertEqual(driven.result().tokens, ref_result.tokens)
        self.assertEqual(driven.result().visits, ref_result.visits)
        self.assertEqual(driven.result().cursors, ref_result.cursors)
        self.assertGreater(len(checkpoints), 3)

        target, draft = driven.target, driven.draft
        for idx, cp in enumerate(checkpoints):
            # Fresh decoder with fresh but identical deterministic bands.
            replay = BlockDecoder(target, draft, 2, E, rich_tapes())
            replay.restore(cp)
            out = replay.run(max_tokens=7)
            self.assertEqual(
                out.tokens, ref_result.tokens,
                msg=f"token mismatch replaying checkpoint {idx} (phase {cp.phase})",
            )
            self.assertEqual(
                out.visits, ref_result.visits,
                msg=f"visit mismatch replaying checkpoint {idx}",
            )
            self.assertEqual(
                out.cursors, ref_result.cursors,
                msg=f"cursor mismatch replaying checkpoint {idx}",
            )
            self.assertEqual(out.phase, ref_result.phase)
            self.assertEqual(out.stop_reason, ref_result.stop_reason)

    def test_restore_at_rejection_point_then_replay_correction(self):
        from support import sixths_trees, tapes_from

        target, draft = sixths_trees()

        def make_decoder():
            return BlockDecoder(
                target, draft, 2, E,
                tapes_from(draft=[F(1, 3)], accept=[F(3, 4)], correct=[F(0)], bonus=[]),
            )

        dec = make_decoder()
        dec.start_block()
        dec.draft_next()
        decision = dec.verify_pending()
        self.assertFalse(decision.accepted)
        self.assertEqual(dec.phase, PHASE_PENDING_CORRECT)
        cp = dec.snapshot()
        self.assertEqual(cp.phase, PHASE_PENDING_CORRECT)
        self.assertIsNotNone(cp.rejection)

        # Finish the original from the rejection checkpoint.
        original_correction = dec.correct()
        original = dec.result()
        self.assertEqual(original.tokens, (B,))

        # Restore the same checkpoint into a fresh decoder with identical
        # bands and replay just the correction decision.
        replay = make_decoder()
        replay.restore(cp)
        self.assertEqual(replay.phase, PHASE_PENDING_CORRECT)
        replay_correction = replay.correct()
        again = replay.result()
        self.assertEqual(replay_correction.token, original_correction.token)
        self.assertEqual(again.tokens, original.tokens)
        self.assertEqual(again.visits, original.visits)
        self.assertEqual(again.cursors, original.cursors)

    def test_checkpoint_is_json_safe_and_file_roundtrip(self):
        dec = fresh_decoder()
        dec.run(max_tokens=4)
        cp = dec.snapshot()
        text = cp.to_json()
        # Must be plain JSON with the expected top-level keys.
        parsed = json.loads(text)
        self.assertEqual(parsed["version"], 1)
        self.assertIn("cursors", parsed)
        self.assertIsInstance(parsed["emitted"], list)

        with tempfile.TemporaryDirectory(dir=_HERE, prefix="ckpt-") as tmp:
            path = os.path.join(tmp, "checkpoint.json")
            dec.save_checkpoint(path)
            self.assertTrue(os.path.exists(path))

            target, draft = dec.target, dec.draft
            other = BlockDecoder(target, draft, 2, E, rich_tapes())
            other.load_checkpoint(path)
            self.assertEqual(other.snapshot().to_dict(), cp.to_dict())
            out = other.run(max_tokens=8)
            ref = dec.run(max_tokens=8)
            # NOTE: dec already ran to cap 4; running again with cap 8 continues
            # from its preserved state, so compare against a fresh full run.
            fresh = fresh_decoder()
            fresh_out = fresh.run(max_tokens=8)
            self.assertEqual(out.tokens, fresh_out.tokens)
            self.assertEqual(out.visits, fresh_out.visits)
            self.assertEqual(out.cursors, fresh_out.cursors)
            self.assertEqual(list(ref.tokens[:4]), cp.emitted)

    def test_restore_dict_and_rewinds_cursors(self):
        dec = fresh_decoder()
        dec.run(max_tokens=3)
        cp_dict = dec.snapshot().to_dict()
        self.assertTrue(all(isinstance(k, str) for k in cp_dict["cursors"]))

        fresh = BlockDecoder(dec.target, dec.draft, 2, E, rich_tapes())
        fresh.restore(cp_dict)
        self.assertEqual(fresh.emitted, cp_dict["emitted"])
        self.assertEqual(fresh.tapes.cursors(), cp_dict["cursors"])
        # Rewound cursors mean the next draw reproduces the original band.
        orig_cursors = dict(cp_dict["cursors"])
        self.assertEqual(fresh.cursors, orig_cursors)

    def test_checkpoint_before_any_decision_restores_idle(self):
        dec = fresh_decoder()
        cp = dec.snapshot()
        self.assertEqual(cp.phase, PHASE_IDLE)
        self.assertEqual(cp.emitted, [])
        self.assertEqual(cp.cursors, {"draft": 0, "accept": 0, "correct": 0, "bonus": 0})
        other = fresh_decoder()
        other.restore(cp)
        out = other.run(max_tokens=5)
        ref = fresh_decoder().run(max_tokens=5)
        self.assertEqual(out.tokens, ref.tokens)
        self.assertEqual(out.visits, ref.visits)


class TestInterleavedIndependentBands(unittest.TestCase):
    def test_two_decoders_interleaved_keep_independent_cursors(self):
        target, draft = zero_heavy_pair(max_depth=10)
        ta = rich_tapes()
        tb = rich_tapes()
        da = BlockDecoder(target, draft, 2, E, ta)
        db = BlockDecoder(target, draft, 2, E, tb)

        # Interleave single decisions across the two decoders.
        active = {"drafting", "pending_verify", "pending_correct", "pending_bonus"}
        da.start_block()
        db.start_block()
        for _ in range(30):
            if da.phase in active:
                da.step()
            if db.phase in active:
                db.step()
            if da.phase in ("block_done", "terminated") and db.phase in ("block_done", "terminated"):
                break

        ca, cb = ta.cursors(), tb.cursors()
        # Both used identical deterministic bands and identical trees, so
        # their cursor maps agree; crucially the bundles are distinct objects
        # and advancing one never moves the other.
        self.assertEqual(ca, cb)
        self.assertIsNot(ta.draft, tb.draft)
        before = ta.draft.cursor
        ta.draft.draw()
        self.assertEqual(ta.draft.cursor, before + 1)
        self.assertEqual(tb.draft.cursor, cb["draft"])

    def test_cursor_counts_match_visit_purpose_counts(self):
        dec = fresh_decoder()
        result = dec.run(max_tokens=10)
        counts = {
            "draft": len(result.visits_for("draft_proposal")),
            "accept": len(result.visits_for("acceptance_check")),
            "correct": len(result.visits_for("residual_correction")),
            "bonus": len(result.visits_for("bonus_target")),
        }
        self.assertEqual(counts, result.cursors)
        # Every cursor stays within its band length.
        for purpose, cursor in result.cursors.items():
            self.assertLessEqual(cursor, dec.tapes.by_purpose(purpose).length)


if __name__ == "__main__":
    unittest.main(verbosity=2)
