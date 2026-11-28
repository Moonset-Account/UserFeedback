"""Randomized checks of the internal rectangle algebra."""

import random
import unittest

import mask_selector as ms


def cell_set(rect):
    return set(rect.cells())


def random_rect(rng):
    x0 = rng.randint(-6, 6)
    y0 = rng.randint(-6, 6)
    return ms.Rect(x0, y0, x0 + rng.randint(1, 5), y0 + rng.randint(1, 5))


class DisjointPiecesTests(unittest.TestCase):
    def test_union_matches_cell_union(self):
        rng = random.Random(424242)
        for _ in range(300):
            rects = [random_rect(rng) for _ in range(rng.randint(0, 5))]
            pieces = ms._disjoint_pieces(rects)
            expected = set()
            for rect in rects:
                expected |= cell_set(rect)

            seen = set()
            for piece, source in pieces:
                self.assertIsInstance(piece, ms.Rect)
                self.assertIn(source, range(len(rects)))
                # Every piece lies inside the source rectangle it points at,
                # which is what makes the witness shift valid.
                self.assertTrue(rects[source].contains_rect(piece))
                for cell in piece.cells():
                    self.assertNotIn(cell, seen, msg="pieces must be disjoint")
                    seen.add(cell)
            self.assertEqual(seen, expected)

    def test_empty_input(self):
        self.assertEqual(ms._disjoint_pieces([]), [])

    def test_single_rect_roundtrip(self):
        rect = ms.Rect(1, 2, 4, 6)
        self.assertEqual(ms._disjoint_pieces([rect]), [(rect, 0)])


class SubtractTests(unittest.TestCase):
    def test_subtract_matches_cell_difference(self):
        rng = random.Random(98765)
        for _ in range(300):
            rect = random_rect(rng)
            cutters = [random_rect(rng) for _ in range(rng.randint(0, 4))]
            pieces = ms._subtract_many([rect], cutters)
            expected = cell_set(rect)
            for cutter in cutters:
                expected -= cell_set(cutter)
            actual = set()
            for piece in pieces:
                actual |= cell_set(piece)
            self.assertEqual(actual, expected)

    def test_subtract_returns_untouched_rect(self):
        rect = ms.Rect(0, 0, 2, 2)
        self.assertEqual(ms._subtract_many([rect], []), [rect])
        self.assertEqual(len(ms._subtract_many([rect], [ms.Rect(5, 5, 6, 6)])), 1)

    def test_subtract_full_cover(self):
        self.assertEqual(
            ms._subtract_many([ms.Rect(0, 0, 2, 2)], [ms.Rect(0, 0, 2, 2)]), []
        )


class UnionAreaTests(unittest.TestCase):
    def test_matches_cell_count(self):
        rng = random.Random(31337)
        for _ in range(300):
            rects = [random_rect(rng) for _ in range(rng.randint(0, 5))]
            expected = set()
            for rect in rects:
                expected |= cell_set(rect)
            self.assertEqual(ms._union_area(rects), len(expected))


class AtomTests(unittest.TestCase):
    def test_every_atom_contained_in_one_patch_or_none(self):
        rng = random.Random(5150)
        for _ in range(200):
            regions = [
                (random_rect(rng), index)
                for index in range(rng.randint(1, 3))
            ]
            patch_rects = [random_rect(rng) for _ in range(rng.randint(0, 5))]
            atoms = ms._atomize(regions, patch_rects)
            for atom in atoms:
                for patch in patch_rects:
                    if patch.intersects(atom.rect):
                        self.assertTrue(patch.contains_rect(atom.rect))


if __name__ == "__main__":
    unittest.main()
