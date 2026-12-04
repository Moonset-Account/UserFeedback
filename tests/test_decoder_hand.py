"""Hand-computed exact scenarios for BlockDecoder plus an exhaustive
rational-grid end-to-end cross-check against the branch-weighted checker."""

import os
import sys
import unittest
from fractions import Fraction
from itertools import product

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from block_decoder import (  # noqa: E402
    BlockDecoder,
    Tapes,
    TapeExhaustedError,
    decode,
    exact_decoder_distribution,
)
from block_decoder.decoder import (  # noqa: E402
    PHASE_BLOCK_DONE,
    PHASE_PENDING_CORRECT,
    PHASE_PENDING_VERIFY,
    PHASE_TERMINATED,
)
from support import (  # noqa: E402
    A,
    B,
    E,
    F,
    grid2_trees,
    sixths_trees,
    tapes_from,
    zero_boundary_trees,
)


class TestHandComputedBlock(unittest.TestCase):
    def test_full_block_all_accepted_then_bonus_terminator(self):
        target, draft = sixths_trees()
        tapes = tapes_from(
            draft=[F(1, 4), F(1, 2)],      # -> A at (), then B at (A,)
            accept=[F(1, 3), F(2, 3)],      # accept A (ratio 2/3); accept B at exact tie
            correct=[],
            bonus=[F(5, 6)],                # boundary at B cumulative -> END
        )
        dec = BlockDecoder(target, draft, draft_len=2, terminator=E, tapes=tapes)
        result = dec.run_block()

        self.assertEqual(result.tokens, (A, B, E))
        self.assertEqual(result.stop_reason, "terminator")
        self.assertEqual(result.phase, PHASE_TERMINATED)
        self.assertEqual(result.blocks, 1)
        # Per-purpose cursors: 2 draft, 2 accept, 0 correct, 1 bonus.
        self.assertEqual(
            result.cursors,
            {"draft": 2, "accept": 2, "correct": 0, "bonus": 1},
        )
        # Actually visited prefixes in exact decision order.
        self.assertEqual(
            result.prefixes,
            ((), (), (A,), (A,), (A, B)),
        )
        purposes = [(v.purpose, v.tree, v.prefix, v.slot) for v in result.visits]
        self.assertEqual(
            purposes,
            [
                ("draft_proposal", "draft-sixths", (), 0),
                ("acceptance_check", "target-sixths", (), 0),
                ("draft_proposal", "draft-sixths", (A,), 1),
                ("acceptance_check", "target-sixths", (A,), 1),
                ("bonus_target", "target-sixths", (A, B), 2),
            ],
        )
        # The exact ratio tie at slot 1 is accepted under the <= convention.
        accept_events = [v for v in dec.visits if v.purpose == "acceptance_check"]
        self.assertEqual(len(accept_events), 2)
        # Decision objects carry exact rational evidence.
        self.assertEqual(dec.phase, PHASE_TERMINATED)

    def test_first_rejection_residual_correction_ends_block(self):
        target, draft = sixths_trees()
        tapes = tapes_from(
            draft=[F(1, 3)],          # -> A at root (u=1/3 < 3/6 CDF)
            accept=[F(3, 4)],         # 3/8 > p/q = 2/3 -> reject
            correct=[F(0)],           # residual is {B: 1/6} -> B
            bonus=[],
        )
        dec = BlockDecoder(target, draft, draft_len=2, terminator=E, tapes=tapes)

        dec.start_block()
        prop = dec.draft_next()
        self.assertEqual(prop.token, A)
        self.assertEqual(prop.draft_prob, F(3, 6))
        self.assertEqual(dec.phase, PHASE_PENDING_VERIFY)

        decision = dec.verify_pending()
        self.assertFalse(decision.accepted)
        self.assertEqual(decision.target_prob, F(2, 6))
        self.assertEqual(decision.draft_prob, F(3, 6))
        self.assertEqual(decision.ratio, F(2, 3))
        self.assertEqual(dec.phase, PHASE_PENDING_CORRECT)

        correction = dec.correct()
        self.assertEqual(correction.token, B)
        self.assertEqual(correction.residual, {B: F(1, 6)})
        self.assertEqual(correction.residual_mass, F(1, 6))
        self.assertEqual(dec.phase, PHASE_BLOCK_DONE)

        result = dec.result()
        self.assertEqual(result.tokens, (B,))
        self.assertEqual(result.cursors, {"draft": 1, "accept": 1, "correct": 1, "bonus": 0})
        self.assertEqual(
            result.prefixes, ((), (), ()),
        )
        self.assertEqual(
            [v.purpose for v in result.visits],
            ["draft_proposal", "acceptance_check", "residual_correction"],
        )

    def test_u_zero_tie_accepts_zero_target_probability(self):
        """Exact-rational boundary semantics: u <= p/q accepts at u=0,p=0."""
        target, draft = zero_boundary_trees()
        tapes = tapes_from(
            draft=[F(1, 2), F(0)],   # root boundary -> B; (B,) deterministic B
            accept=[F(0), F(0)],     # both zero-ratio checks hit the u=0 tie
            correct=[],
            bonus=[F(0)],            # (B,B) -> END
        )
        result = decode(target, draft, 2, E, tapes)
        self.assertEqual(result.tokens, (B, B, E))
        self.assertEqual(result.stop_reason, "terminator")
        self.assertEqual(result.cursors, {"draft": 2, "accept": 2, "correct": 0, "bonus": 1})

    def test_positive_draw_rejects_zero_ratio_then_residual_terminates(self):
        target, draft = zero_boundary_trees()
        tapes = tapes_from(
            draft=[F(1, 2), F(0)],
            accept=[F(0), F(1, 100)],  # slot0 tie accepts B; slot1 u>0 rejects
            correct=[F(0)],            # residual at (B,) is {END: 1}
            bonus=[],
        )
        dec = BlockDecoder(target, draft, 2, E, tapes)
        result = dec.run_block()
        self.assertEqual(result.tokens, (B, E))
        self.assertEqual(result.stop_reason, "terminator")
        self.assertEqual(
            result.cursors, {"draft": 2, "accept": 2, "correct": 1, "bonus": 0}
        )
        self.assertEqual(
            [v.purpose for v in result.visits],
            [
                "draft_proposal", "acceptance_check",
                "draft_proposal", "acceptance_check",
                "residual_correction",
            ],
        )

    def test_tape_exhaustion_is_loud(self):
        target, draft = sixths_trees()
        # No accept band values at all.
        dec = BlockDecoder(target, draft, 2, E, tapes_from(draft=[F(1, 4)]))
        dec.start_block()
        dec.draft_next()
        with self.assertRaises(TapeExhaustedError):
            dec.verify_pending()

    def test_draft_len_must_be_positive(self):
        target, draft = grid2_trees()
        with self.assertRaises(ValueError):
            BlockDecoder(target, draft, 0, E, tapes_from())

    def test_max_tokens_zero_returns_empty(self):
        target, draft = sixths_trees()
        result = decode(target, draft, 2, E, tapes_from(draft=[F(1, 4)]), max_tokens=0)
        self.assertEqual(result.tokens, ())
        self.assertEqual(result.stop_reason, "max_tokens")
        self.assertEqual(result.visits, ())
        self.assertEqual(result.cursors, {"draft": 0, "accept": 0, "correct": 0, "bonus": 0})

    def test_max_tokens_one_stops_mid_block_then_resumes(self):
        target, draft = sixths_trees()
        # Full K=2 script supplied upfront; the cap stops after the first
        # emission while the block is still at slot 1.
        tapes = tapes_from(
            draft=[F(1, 4), F(1, 2)],
            accept=[F(1, 3), F(2, 3)],
            correct=[],
            bonus=[F(5, 6)],
        )
        dec = BlockDecoder(target, draft, 2, E, tapes)
        first = dec.run(max_tokens=1)
        self.assertEqual(first.tokens, (A,))
        self.assertEqual(first.stop_reason, "max_tokens")
        self.assertEqual(dec.phase, "drafting")
        self.assertEqual(dec.slot, 1)
        self.assertEqual(dec.cursors, {"draft": 1, "accept": 1, "correct": 0, "bonus": 0})

        # Resume the same decoder with a larger cap; the unconsumed tape
        # values drive the rest of the block to the terminator.
        second = dec.run(max_tokens=10)
        self.assertEqual(second.tokens, (A, B, E))
        self.assertEqual(second.stop_reason, "terminator")
        self.assertEqual(
            second.cursors, {"draft": 2, "accept": 2, "correct": 0, "bonus": 1}
        )
        self.assertEqual(
            second.prefixes, ((), (), (A,), (A,), (A, B))
        )


class TestExhaustiveGridCrossCheck(unittest.TestCase):
    """Enumerate every rational grid script for the aligned grid2 fixture and
    tally the REAL decoder outputs as exact counts; compare the normalized
    tally with the branch-weighted exact distribution."""

    def test_all_16_grid_scripts_match_exact_law(self):
        target, draft = grid2_trees()
        grid = [F(1, 4), F(3, 4)]  # midpoints of D=2 cells; avoid boundaries
        tally: dict[tuple[int, ...], int] = {}
        total = 0
        for ud, ua, uc, ub in product(grid, repeat=4):
            tapes = Tapes.from_values(
                draft=[ud], accept=[ua], correct=[uc], bonus=[ub]
            )
            dec = BlockDecoder(target, draft, draft_len=1, terminator=E, tapes=tapes)
            result = dec.run_block()
            seq = tuple(result.tokens)
            tally[seq] = tally.get(seq, 0) + 1
            total += 1

        self.assertEqual(total, 16)
        # Hand-derived exact tally: (A,B) x4, (A,E) x4, (E,) x8.
        self.assertEqual(
            tally,
            {(A, B): 4, (A, E): 4, (E,): 8},
        )
        empirical = {seq: F(count, total) for seq, count in tally.items()}
        exact = exact_decoder_distribution(target, draft, 1, E, max_len=2)
        self.assertEqual(empirical, exact)
        self.assertEqual(sum(exact.values(), F(0)), F(1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
