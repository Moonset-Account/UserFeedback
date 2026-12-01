"""几何变换、朝向去重与布局规范化测试。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fragment_match.geometry import (
    PlacedPiece,
    Segment,
    canonical_layout_key,
    orient_piece,
    all_orientations,
)
from fragment_match.model import Marker, Piece
from fragment_match.synthetic import l_shaped_polyomino


class OrientationTests(unittest.TestCase):

    def test_rotation_preserves_cells_and_rebases_box(self):
        piece = Piece.rectangle("P", 3, 1, teeth={"south": [1, 2, 3]})
        r0 = orient_piece(piece, 0)
        r1 = orient_piece(piece, 1)
        self.assertEqual(r0.width, 3)
        self.assertEqual(r0.height, 1)
        self.assertEqual(r1.width, 1)
        self.assertEqual(r1.height, 3)
        self.assertEqual(len(r1.cells), 3)
        xs = {x for x, _ in r1.cells}
        ys = {y for _, y in r1.cells}
        self.assertEqual(xs, {0})
        self.assertEqual(ys, {0, 1, 2})

    def test_four_rotations_cycle_back(self):
        piece = Piece.rectangle("P", 2, 1, teeth={"south": [1, 2]})
        cells0 = orient_piece(piece, 0).cells
        cells4 = orient_piece(piece, 4).cells
        self.assertEqual(cells0, cells4)

    def test_all_orientations_collapse_symmetric_piece(self):
        square = Piece.rectangle(
            "Q", 1, 1,
            teeth={"north": [5], "south": [5], "east": [5], "west": [5]},
        )
        variants = all_orientations(square)
        # 旋转/翻面后几何与齿形完全重合，8 个参数组合折叠为一个等价朝向。
        self.assertEqual(len(variants), 1)

    def test_symmetric_geometry_but_flip_sensitive_markers(self):
        square = Piece.rectangle(
            "Q", 1, 1,
            teeth={"north": [5], "south": [5], "east": [5], "west": [5]},
            markers=[Marker("north", 0, "side")],
        )
        variants = all_orientations(square)
        # marker 只在一条边的一个端点：旋转落到 4 条边、翻面再产生镜像，
        # 共 8 个互不相同的等价朝向。
        self.assertEqual(len(variants), 8)

    def test_rotation_symmetric_marker_layout_collapses_rotations(self):
        # 四条边的两个端点都带同 label，旋转后签名一致，折叠为 1 个朝向。
        square = Piece.rectangle(
            "Q", 1, 1,
            teeth={"north": [5], "south": [5], "east": [5], "west": [5]},
            markers=[
                Marker("north", 0, "x"), Marker("north", 1, "x"),
                Marker("south", 0, "x"), Marker("south", 1, "x"),
                Marker("east", 0, "x"), Marker("east", 1, "x"),
                Marker("west", 0, "x"), Marker("west", 1, "x"),
            ],
        )
        variants = all_orientations(square)
        # 四顶点同 label 且四边同齿：旋转与翻面全部重合为一个等价类。
        self.assertEqual(len(variants), 1)

    def test_asymmetric_piece_keeps_eight_or_fewer_distinct_orientations(self):
        piece = Piece.rectangle(
            "Q", 2, 1,
            teeth={"north": [1, 2], "south": [3, 4],
                   "east": [5], "west": [6]},
        )
        variants = all_orientations(piece)
        self.assertLessEqual(len(variants), 8)
        signatures = {v.signature() for v in variants}
        self.assertEqual(len(signatures), len(variants))

    def test_flip_is_distinct_from_rotation_for_markers(self):
        piece = Piece.rectangle(
            "Q", 2, 1,
            markers=[Marker("south", 0, "only-left")],
        )
        no_flip = orient_piece(piece, 0, flipped=False)
        flipped = orient_piece(piece, 0, flipped=True)
        self.assertNotEqual(no_flip.signature(), flipped.signature())

    def test_polyomino_internal_boundary_not_emitted(self):
        piece = l_shaped_polyomino()
        oriented = orient_piece(piece, 0)
        # L 形 4 格的周长是 10 条单位边段。
        self.assertEqual(len(oriented.segments), 10)


class CanonicalizationTests(unittest.TestCase):

    def _placed(self, piece_id, cells):
        return PlacedPiece(
            piece_id=piece_id, rotation=0, flipped=False,
            translation=(0, 0),
            cells=tuple(cells),
            segments=(),
        )

    def test_translation_and_rotation_do_not_create_false_variants(self):
        layout = [
            self._placed("A", [(0, 0), (1, 0)]),
            self._placed("B", [(0, 1), (1, 1)]),
        ]
        shifted = [
            PlacedPiece("A", 0, False, (5, -7),
                        tuple((x + 5, y - 7) for x, y in layout[0].cells),
                        ()),
            PlacedPiece("B", 0, False, (5, -7),
                        tuple((x + 5, y - 7) for x, y in layout[1].cells),
                        ()),
        ]
        self.assertEqual(canonical_layout_key(layout),
                         canonical_layout_key(shifted))

    def test_reflection_is_not_erased(self):
        # 用齿形内容区分左右侧，使镜像无法被整体旋转还原。
        left_a = [
            PlacedPiece(
                "A", 0, False, (0, 0), ((0, 0),),
                (Segment((0, 0), (1, 0), 9, ()),),
            ),
            PlacedPiece(
                "B", 0, False, (0, 0), ((1, 0),),
                (Segment((1, 0), (2, 0), 8, ()),),
            ),
        ]
        mirrored = [
            PlacedPiece(
                "A", 0, False, (0, 0), ((1, 0),),
                (Segment((1, 0), (2, 0), 9, ()),),
            ),
            PlacedPiece(
                "B", 0, False, (0, 0), ((0, 0),),
                (Segment((0, 0), (1, 0), 8, ()),),
            ),
        ]
        self.assertNotEqual(canonical_layout_key(left_a),
                            canonical_layout_key(mirrored))


if __name__ == "__main__":
    unittest.main()
