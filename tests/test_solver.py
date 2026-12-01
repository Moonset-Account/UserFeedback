"""枚举求解、双目标优化与接缝地位判定测试。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fragment_match import (
    SeamStatus,
    classify_seam,
    render_ascii,
    solve,
    witness_from_json,
    witness_to_json,
)
from fragment_match.model import Marker, Piece
from fragment_match.synthetic import (
    eight_piece_strip,
    four_piece_block,
    four_piece_identical,
    l_shaped_polyomino,
    three_piece_optional_seam,
    two_piece_conflict,
    two_piece_line_broken,
    two_piece_missing_teeth,
    two_piece_strip,
)
from fragment_match import geometry as _geometry


def _free_shape(witness) -> tuple:
    """忽略片号，返回整体旋转/平移归一后的纯格子形状。"""
    best = None
    for rotation in range(4):
        rotated = [_geometry._global_rotate(p, rotation)
                   for p in witness.pieces]
        rebased = _geometry._rebase_layout(rotated)
        cells = tuple(sorted(c for p in rebased for c in p.cells))
        best = cells if best is None else min(best, cells)
    return best


class BasicSolveTests(unittest.TestCase):

    def test_single_piece_is_feasible_without_seams(self):
        piece = Piece.rectangle("solo", 2, 2)
        result = solve([piece])
        self.assertTrue(result.feasible)
        self.assertEqual(result.matched_teeth, 0)
        self.assertEqual(result.unexplained_markers, 0)
        # 无 marker 的矩形旋转/翻面签名等价，规范化后仅一个见证。
        self.assertEqual(result.witness_count, 1)
        self.assertEqual(result.seam_statuses, {})

    def test_single_piece_marker_on_outer_boundary_is_unexplained(self):
        piece = Piece.rectangle(
            "solo", 2, 2, markers=[Marker("north", 1, "L")])
        result = solve([piece])
        self.assertTrue(result.feasible)
        self.assertEqual(result.unexplained_markers, 1)

    def test_two_piece_strip_mandatory_seam_and_continuous_lines(self):
        result = solve(list(two_piece_strip()))
        self.assertTrue(result.feasible)
        self.assertEqual(result.matched_teeth, 1)
        self.assertEqual(result.unexplained_markers, 0)
        status = classify_seam(result, "B", "A")
        self.assertEqual(status, SeamStatus.MANDATORY)
        for witness in result.witnesses:
            pair = witness.seams[0][0]
            self.assertEqual(set(pair), {"A", "B"})
            self.assertIn("_A", render_ascii(witness))

    def test_missing_teeth_are_wildcards_but_real_teeth_still_count(self):
        result = solve(list(two_piece_missing_teeth()))
        self.assertTrue(result.feasible)
        # 边长 3，唯一实齿位置命中，其余两位缺齿通配。
        self.assertEqual(result.matched_teeth, 3)
        self.assertEqual(result.unexplained_markers, 0)

    def test_orphan_marker_penalized_but_does_not_block_assembly(self):
        result = solve(list(two_piece_line_broken()))
        self.assertTrue(result.feasible)
        # 孤儿横线只在一个世界点出现，按“点+label”计一次无法解释。
        self.assertEqual(result.unexplained_markers, 1)

    def test_tooth_conflict_has_no_feasible_layout(self):
        result = solve(list(two_piece_conflict()))
        self.assertFalse(result.feasible)
        self.assertEqual(result.witnesses, ())
        with self.assertRaises(ValueError):
            classify_seam(result, "A", "B")

    def test_marker_label_conflict_blocks_seam(self):
        x_markers = [
            Marker("north", 0, "X"), Marker("south", 0, "X"),
            Marker("east", 0, "X"), Marker("west", 0, "X"),
        ]
        y_markers = [
            Marker("north", 0, "Y"), Marker("south", 0, "Y"),
            Marker("east", 0, "Y"), Marker("west", 0, "Y"),
        ]
        a = Piece.rectangle(
            "A", 1, 1, teeth={"south": [1]}, markers=x_markers)
        b = Piece.rectangle(
            "B", 1, 1, teeth={"north": [1]}, markers=y_markers)
        result = solve([a, b])
        # 任何接触点上 X/Y 都冲突，两片无法形成连通整体。
        self.assertFalse(result.feasible)


class ObjectiveAndStatusTests(unittest.TestCase):

    def test_lexicographic_objective_teeth_before_markers(self):
        # 同两片：高齿匹配布局带孤儿横线，低齿匹配布局没有横线。
        rich = Piece.rectangle(
            "R", 1, 1,
            teeth={"south": [7], "north": [0], "east": [0], "west": [0]},
            markers=[Marker("south", 0, "orphan")],
        )
        mate = Piece.rectangle(
            "M", 1, 1,
            teeth={"north": [7], "south": [0], "east": [0], "west": [0]},
        )
        result = solve([rich, mate])
        self.assertTrue(result.feasible)
        # 即使带 1 个无法解释横线，齿匹配优先。
        self.assertEqual(result.matched_teeth, 1)
        self.assertEqual(result.unexplained_markers, 1)

    def test_mandatory_optional_and_excluded_seam_classification(self):
        result = solve(list(three_piece_optional_seam()))
        self.assertTrue(result.feasible)
        self.assertGreaterEqual(result.witness_count, 2)
        # A 用南北两条不同接口齿分别固定 B、C，两条接缝在每个最优解中
        # 都必然出现；B、C 外露齿集合互不相交，永远无法直接相邻。
        self.assertEqual(classify_seam(result, "A", "B"),
                         SeamStatus.MANDATORY)
        self.assertEqual(classify_seam(result, "A", "C"),
                         SeamStatus.MANDATORY)
        self.assertEqual(classify_seam(result, "B", "C"),
                         SeamStatus.EXCLUDED)

    def test_four_piece_block_closes_around_cycle_without_overlap(self):
        pieces = list(four_piece_block())
        result = solve(pieces)
        self.assertTrue(result.feasible)
        witness = result.witness()
        all_cells = [cell for p in witness.pieces for cell in p.cells]
        self.assertEqual(len(all_cells), len(set(all_cells)))
        # 2x2 闭合块内部有 4 条接缝、每条贡献 1 齿。
        self.assertEqual(result.matched_teeth, 4)
        seam_pairs = {tuple(sorted(pair)) for pair, _ in witness.seams}
        self.assertEqual(len(seam_pairs), 4)

    def test_identical_four_pieces_enumerate_labelings_without_false_variants(self):
        result = solve(list(four_piece_identical()))
        self.assertTrue(result.feasible)
        # 四片完全相同且无约束，唯一自由形状是 2x2 方块；整体平移/旋转已
        # 消去，剩下的 24 个见证是 4 个不同片号在 4 个格子上的标注 (4!)。
        self.assertEqual(result.witness_count, 24)
        keys = {w.canonical_key() for w in result.witnesses}
        self.assertEqual(len(keys), result.witness_count)
        free_shapes = set()
        for witness in result.witnesses:
            cells = [cell for p in witness.pieces for cell in p.cells]
            self.assertEqual(len(cells), 4)
            self.assertEqual(len(set(cells)), 4)
            free_shapes.add(_free_shape(witness))
        self.assertEqual(free_shapes, {
            ((0, 0), (0, 1), (1, 0), (1, 1)),
        })

    def test_eight_piece_unique_chain(self):
        result = solve(list(eight_piece_strip()))
        self.assertTrue(result.feasible)
        self.assertEqual(len(result.witness().pieces), 8)
        # 7 条接缝各 1 齿；每条横线在接缝两侧对齐，无法解释数为 0。
        self.assertEqual(result.matched_teeth, 7)
        self.assertEqual(result.unexplained_markers, 0)
        # 翻面与不翻面各产生一个镜像见证；镜像不是整体运动，不被规范化合并。
        self.assertEqual(result.witness_count, 2)
        flips = {
            flipped
            for witness in result.witnesses
            for p in witness.pieces
            for flipped in (p.flipped,)
        }
        self.assertEqual(flips, {True, False})
        for witness in result.witnesses:
            ordered_ids = [
                p.piece_id for p in
                sorted(witness.pieces, key=lambda p: p.cells[0])
            ]
            self.assertEqual(sorted(ordered_ids),
                             [f"S{i}" for i in range(1, 9)])

    def test_l_shaped_polyomino_keeps_single_connected_footprint(self):
        result = solve([l_shaped_polyomino()])
        self.assertTrue(result.feasible)
        witness = result.witness()
        cells = [cell for p in witness.pieces for cell in p.cells]
        # L 形 4 格，轮廓非矩形但内部不产生任何接缝。
        self.assertEqual(len(cells), 4)
        self.assertEqual(len(set(cells)), 4)
        self.assertEqual(witness.seams, ())
        # 周长 10 条单位边段。
        self.assertEqual(sum(len(p.segments) for p in witness.pieces), 10)

    def test_witness_json_roundtrip_and_render(self):
        result = solve(list(two_piece_strip()))
        witness = result.witness()
        payload = witness_to_json(witness)
        rebuilt = witness_from_json(payload)
        self.assertEqual(rebuilt, witness)
        drawing = render_ascii(witness)
        self.assertIn("matched_teeth=1", drawing)


class GuardTests(unittest.TestCase):

    def test_rejects_more_than_eight_pieces(self):
        pieces = [Piece.rectangle(f"P{i}", 1, 1) for i in range(9)]
        with self.assertRaises(ValueError):
            solve(pieces)

    def test_rejects_duplicate_ids_and_unknown_query(self):
        pieces = [Piece.rectangle("X", 1, 1), Piece.rectangle("X", 1, 1)]
        with self.assertRaises(ValueError):
            solve(pieces)
        ok = [Piece.rectangle("X", 1, 1), Piece.rectangle("Y", 1, 1)]
        with self.assertRaises(ValueError):
            solve(ok, query_seams=[("X", "Z")])


if __name__ == "__main__":
    unittest.main()
