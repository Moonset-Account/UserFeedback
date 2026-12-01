"""模型校验与边序列约定测试。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fragment_match.model import Marker, Piece, SIDES, OPPOSITE_SIDE
from fragment_match.edges import evaluate_edge_pair


class ModelValidationTests(unittest.TestCase):

    def test_rectangle_defaults_to_all_missing_teeth(self):
        piece = Piece.rectangle("P", 2, 3)
        self.assertEqual(piece.teeth["north"], (None, None))
        self.assertEqual(piece.teeth["south"], (None, None))
        self.assertEqual(piece.teeth["east"], (None, None, None))
        self.assertEqual(piece.teeth["west"], (None, None, None))
        self.assertEqual(len(piece.cells), 6)

    def test_rejects_bad_dimensions_and_identifiers(self):
        with self.assertRaises(ValueError):
            Piece.rectangle("", 1, 1)
        with self.assertRaises(ValueError):
            Piece.rectangle("P", 0, 1)
        with self.assertRaises(TypeError):
            Piece.rectangle("P", 1, 1, teeth={"north": ["x"]})  # type: ignore[dict-item]

    def test_rejects_wrong_tooth_length(self):
        with self.assertRaises(ValueError):
            Piece.rectangle("P", 3, 1, teeth={"south": [1, 2]})

    def test_accepts_consecutive_missing_teeth(self):
        piece = Piece.rectangle("P", 4, 1,
                                teeth={"south": [1, None, None, 2]})
        self.assertEqual(piece.teeth["south"][1:3], (None, None))

    def test_marker_offset_bounds_and_duplicates(self):
        Marker("north", 1, "x")  # 边界值合法
        with self.assertRaises(ValueError):
            Marker("north", -1, "x")
        with self.assertRaises(ValueError):
            Piece(
                "P", 1, 1,
                markers=[Marker("north", 0, "a"), Marker("north", 0, "b")],
            )
        with self.assertRaises(ValueError):
            Piece("P", 1, 1, markers=[Marker("north", 2, "far")])

    def test_polyomino_must_be_connected_and_inside_box(self):
        with self.assertRaises(ValueError):
            Piece("P", 2, 2, cells=[(0, 0), (1, 1)])
        with self.assertRaises(ValueError):
            Piece("P", 2, 2, cells=[(0, 0), (2, 0)])
        piece = Piece("P", 2, 2, cells=[(0, 0), (1, 0), (1, 1)])
        self.assertEqual(len(piece.cells), 3)

    def test_piece_is_frozen_and_dict_roundtrip(self):
        piece = Piece.rectangle(
            "P", 2, 1,
            teeth={"south": [1, None]},
            markers=[Marker("south", 1, "L")],
        )
        with self.assertRaises(Exception):
            piece.width = 5  # type: ignore[misc]
        again = Piece.from_dict(piece.to_dict())
        self.assertEqual(again, piece)

    def test_side_opposite_table(self):
        self.assertEqual(OPPOSITE_SIDE["north"], "south")
        self.assertEqual(OPPOSITE_SIDE["east"], "west")
        self.assertEqual(set(SIDES), set(OPPOSITE_SIDE))


class EdgePairTests(unittest.TestCase):

    def test_reverse_match_requires_reversed_sequence(self):
        a = Piece.rectangle("A", 3, 1, teeth={"south": [1, 2, 3]})
        good = Piece.rectangle("B", 3, 1,
                               teeth={"north": [3, 2, 1]})
        bad = Piece.rectangle("C", 3, 1,
                              teeth={"north": [1, 4, 3]})
        ok = evaluate_edge_pair(a, "south", good, "north")
        self.assertTrue(ok.compatible)
        self.assertEqual(ok.matched_teeth, 3)
        self.assertEqual(ok.conflicts, ())
        nope = evaluate_edge_pair(a, "south", bad, "north")
        self.assertFalse(nope.compatible)
        # 反向后为 [3, 4, 1]：没有任何位置与 [1, 2, 3] 相等。
        self.assertEqual(nope.matched_teeth, 0)
        self.assertEqual(nope.conflicts, (0, 1, 2))

    def test_missing_tooth_is_wildcard(self):
        a = Piece.rectangle("A", 3, 1,
                            teeth={"south": [4, None, None]})
        b = Piece.rectangle("B", 3, 1,
                            teeth={"north": [9, 9, 4]})
        result = evaluate_edge_pair(a, "south", b, "north")
        self.assertTrue(result.compatible)
        self.assertEqual(result.matched_teeth, 3)
        self.assertEqual(result.missing_positions, (1, 2))

    def test_marker_alignment_uses_reversed_offsets(self):
        a = Piece.rectangle(
            "A", 2, 1,
            teeth={"south": [1, 1]},
            markers=[Marker("south", 0, "L1"), Marker("south", 2, "L2")],
        )
        b = Piece.rectangle(
            "B", 2, 1,
            teeth={"north": [1, 1]},
            markers=[Marker("north", 2, "L1"), Marker("north", 0, "L2")],
        )
        result = evaluate_edge_pair(a, "south", b, "north")
        self.assertTrue(result.marker_continuous)
        self.assertEqual(result.aligned_markers, 2)
        self.assertEqual(result.unexplained_markers, 0)

    def test_orphan_and_mislabeled_markers(self):
        a = Piece.rectangle("A", 1, 1, teeth={"south": [1]},
                            markers=[Marker("south", 0, "only")])
        b = Piece.rectangle("B", 1, 1, teeth={"north": [1]})
        result = evaluate_edge_pair(a, "south", b, "north")
        self.assertTrue(result.compatible)
        self.assertFalse(result.marker_continuous)
        self.assertEqual(result.unexplained_markers, 1)

        c = Piece.rectangle(
            "C", 1, 1, teeth={"south": [1]},
            markers=[Marker("south", 0, "X")],
        )
        d = Piece.rectangle(
            "D", 1, 1, teeth={"north": [1]},
            markers=[Marker("north", 1, "Y")],
        )
        clash = evaluate_edge_pair(c, "south", d, "north")
        self.assertFalse(clash.compatible)
        self.assertTrue(clash.unexplained_markers >= 1)

    def test_length_mismatch_raises(self):
        a = Piece.rectangle("A", 2, 1)
        b = Piece.rectangle("B", 1, 1)
        with self.assertRaises(ValueError):
            evaluate_edge_pair(a, "south", b, "north")


if __name__ == "__main__":
    unittest.main()
