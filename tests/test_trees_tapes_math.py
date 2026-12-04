"""Tests for exact trees, rational tapes and the shared math primitives."""

import os
import sys
import unittest
from fractions import Fraction

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from block_decoder import (  # noqa: E402
    RationalTape,
    TapeExhaustedError,
    Tapes,
    TokenTree,
    MissingPrefixError,
    acceptance_holds,
    inverse_cdf_token,
    positive_residual,
    grid_tape,
)
from block_decoder.rational import sample_residual  # noqa: E402
from support import A, B, E, F  # noqa: E402


class TestTokenTree(unittest.TestCase):
    def test_exact_fraction_coercion_and_zero_entries(self):
        # String fractions and Fraction values are exact; token lookup for
        # an unlisted token yields 0 and a missing node raises.
        tree = TokenTree(
            "t",
            {
                (): {0: "1/3", 1: F(1, 3), 2: F(1, 3)},
                (0,): {0: F(1), 1: F(0), 2: F(0)},
            },
        )
        self.assertEqual(tree.prob((), 0), F(1, 3))
        self.assertEqual(tree.prob((), 1), F(1, 3))
        self.assertEqual(tree.prob((), 2), F(1, 3))
        self.assertEqual(tree.prob((), 99), F(0))  # absent token => 0
        with self.assertRaises(MissingPrefixError):
            tree.distribution((9, 9))
        self.assertTrue(tree.has_prefix(()))
        self.assertFalse(tree.has_prefix((9,)))

    def test_float_coercion_is_exact_binary(self):
        # A float is accepted but converted via Fraction(float): the node is
        # normalized against that exact rational value, so mixing an
        # approximate float with exact thirds is rejected by validation.
        with self.assertRaises(ValueError):
            TokenTree("float-mix", {(): {0: F(1, 3), 1: F(1, 3), 2: 1 / 3}})
        # A single float probability plus its complement normalizes exactly
        # because Fraction(0.5) == 1/2.
        tree = TokenTree("float-ok", {(): {0: 0.5, 1: 0.5}})
        self.assertEqual(tree.prob((), 0), F(1, 2))

    def test_zero_protected_branch_is_stored(self):
        tree = TokenTree("z", {(): {A: F(1, 2), B: F(0), E: F(1, 2)}})
        dist = tree.distribution(())
        self.assertIn(B, dist)
        self.assertEqual(dist[B], F(0))

    def test_invalid_distributions_raise(self):
        with self.assertRaises(ValueError):
            TokenTree("bad-sum", {(): {0: F(1, 2), 1: F(1, 3)}})
        with self.assertRaises(ValueError):
            TokenTree("negative", {(): {0: F(-1, 2), 1: F(3, 2)}})
        with self.assertRaises(ValueError):
            TokenTree("bad-token", {(): {"x": F(1)}})
        with self.assertRaises(ValueError):
            TokenTree("", {(): {0: F(1)}})

    def test_string_fraction_nodes_validate(self):
        tree = TokenTree("str", {(0,): {0: "1/4", 1: "3/4"}})
        self.assertEqual(tree.prob((0,), 1), F(3, 4))


class TestRationalTape(unittest.TestCase):
    def test_draw_cursor_and_exhaustion(self):
        tape = RationalTape("t", [F(0), F(1, 2), "1/3"])
        self.assertEqual(tape.cursor, 0)
        self.assertEqual(tape.draw(), F(0))
        self.assertEqual(tape.cursor, 1)
        self.assertEqual(tape.draw(), F(1, 2))
        self.assertEqual(tape.draw(), F(1, 3))
        self.assertEqual(tape.cursor, 3)
        self.assertEqual(len(tape), 3)
        with self.assertRaises(TapeExhaustedError):
            tape.draw()

    def test_values_must_be_unit_interval(self):
        with self.assertRaises(Exception):
            RationalTape("bad", [F(1)])  # u=1 is not a valid uniform draw
        with self.assertRaises(Exception):
            RationalTape("bad", [F(-1, 10)])

    def test_seek_reset_and_restore(self):
        tape = RationalTape("t", [F(1, 10), F(2, 10), F(3, 10)])
        tape.draw(); tape.draw()
        self.assertEqual(tape.cursor, 2)
        tape.seek(0)
        self.assertEqual(tape.draw(), F(1, 10))
        tape.restore_cursor(2)
        self.assertEqual(tape.cursor_state(), 2)
        tape.reset()
        self.assertEqual(tape.cursor, 0)
        with self.assertRaises(Exception):
            tape.seek(99)

    def test_grid_tape_exact(self):
        mid = grid_tape("mid", 2, midpoint=True)
        self.assertEqual(mid.values(), (F(1, 4), F(3, 4)))
        lattice = grid_tape("lat", 3, midpoint=False)
        self.assertEqual(lattice.values(), (F(0), F(1, 3), F(2, 3)))

    def test_tapes_bundle_cursors_independent(self):
        tapes = Tapes.from_values(
            draft=[F(1, 2)], accept=[F(1, 3), F(2, 3)], correct=[], bonus=[F(1, 4)]
        )
        tapes.draft.draw()
        tapes.accept.draw()
        tapes.bonus.draw()
        self.assertEqual(tapes.cursors(), {"draft": 1, "accept": 1, "correct": 0, "bonus": 1})
        tapes.restore_cursors({"draft": 0, "accept": 0})
        self.assertEqual(tapes.draft.cursor, 0)
        self.assertEqual(tapes.accept.cursor, 0)
        self.assertEqual(tapes.bonus.cursor, 1)
        self.assertIs(tapes.by_purpose("draft"), tapes.draft)
        with self.assertRaises(Exception):
            tapes.by_purpose("nope")

    def test_synthetic_bands_are_interior_and_deterministic(self):
        t1 = Tapes.synthetic(draft_count=5, seed=1)
        t2 = Tapes.synthetic(draft_count=5, seed=1)
        self.assertEqual(t1.draft.values(), t2.draft.values())
        for v in t1.draft.values():
            self.assertTrue(0 < v < 1)
        # Different purpose bands are independent sequences.
        self.assertNotEqual(t1.draft.values(), t1.accept.values())


class TestExactMath(unittest.TestCase):
    def test_inverse_cdf_boundary_convention(self):
        dist = {A: F(1, 2), B: F(1, 2)}
        # u exactly on the A/B boundary goes to B (half-open intervals).
        self.assertEqual(inverse_cdf_token(dist, F(1, 2)), B)
        self.assertEqual(inverse_cdf_token(dist, F(0)), A)
        self.assertEqual(inverse_cdf_token(dist, F(1, 3)), A)
        self.assertEqual(inverse_cdf_token(dist, F(3, 4)), B)
        # Zero-prob token never selected.
        dist0 = {A: F(1, 2), B: F(0), E: F(1, 2)}
        for u in (F(0), F(1, 4), F(1, 2), F(3, 4)):
            self.assertIn(inverse_cdf_token(dist0, u), (A, E))

    def test_acceptance_predicate_exact_ties(self):
        p, q = F(1, 3), F(1, 2)  # ratio 2/3
        self.assertTrue(acceptance_holds(F(2, 3), p, q))  # exact equality -> accept
        self.assertTrue(acceptance_holds(F(0), F(0), F(1, 2)))  # u=0, p=0 tie
        self.assertFalse(acceptance_holds(F(3, 4), p, q))  # 3/8 > 1/3
        self.assertTrue(acceptance_holds(F(99, 100), F(1), F(1, 2)))  # p>=q always

    def test_positive_residual_and_sample(self):
        p = {A: F(2, 6), B: F(2, 6), E: F(2, 6)}
        q = {A: F(3, 6), B: F(1, 6), E: F(2, 6)}
        res = positive_residual(p, q)
        self.assertEqual(res, {B: F(1, 6)})
        token, got_res, mass = sample_residual(p, q, F(0))
        self.assertEqual(token, B)
        self.assertEqual(mass, F(1, 6))
        # Split residual 1/2 vs 1/2 with a boundary draw.
        p2 = {A: F(1, 3), B: F(1, 3), E: F(1, 3)}
        q2 = {A: F(1, 2), B: F(1, 4), E: F(1, 4)}
        res2 = positive_residual(p2, q2)
        self.assertEqual(res2, {B: F(1, 12), E: F(1, 12)})
        # u=1/2 -> scaled point u*Z with Z=1/6 -> 1/12 exactly on B/E
        # boundary; strict < assigns to E.
        tok, _, _ = sample_residual(p2, q2, F(1, 2))
        self.assertEqual(tok, E)
        tok0, _, _ = sample_residual(p2, q2, F(1, 4))
        self.assertEqual(tok0, B)

    def test_residual_empty_raises(self):
        with self.assertRaises(ValueError):
            sample_residual({A: F(1)}, {A: F(1)}, F(1, 2))


if __name__ == "__main__":
    unittest.main(verbosity=2)
