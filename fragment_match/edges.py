"""两条边能否配对的局部判定（不依赖全局布局）。

边序列按绕碎片逆时针方向记录，所以物理上贴合的一对边在输入序列中
方向相反：评估时将第二侧序列整体反转再逐位比较。缺齿 ``None`` 是
通配位置，两个非空齿形必须相等才算该位匹配。

横线交点同样按反转后的偏移对齐；同一偏移两侧都有横线时要求 label
相同，只出现在一侧的横线计入无法解释数。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import OPPOSITE_SIDE, Piece


@dataclass(frozen=True, slots=True)
class EdgePairResult:
    """单边对配对评估结果。"""

    piece_a_id: str
    side_a: str
    piece_b_id: str
    side_b: str
    length: int
    matched_teeth: int
    missing_positions: tuple[int, ...]
    conflicts: tuple[int, ...]
    aligned_markers: int
    unexplained_markers: int
    compatible: bool
    marker_continuous: bool

    @property
    def score(self) -> tuple[int, int]:
        """双目标局部得分（匹配齿数，无法解释横线数的相反数）。"""
        return self.matched_teeth, -self.unexplained_markers


def evaluate_edge_pair(
    piece_a: Piece,
    side_a: str,
    piece_b: Piece,
    side_b: str,
) -> EdgePairResult:
    """评估两条边在反向吻合规则下的配对情况。

    Args:
        piece_a / side_a: 第一片碎片及其边。
        piece_b / side_b: 第二片碎片及其边。两条边通常互为对面
            （north-south 或 east-west），长度不一致则直接不兼容。
    """
    if side_a not in OPPOSITE_SIDE:
        raise ValueError(f"未知边: {side_a!r}")
    if side_b not in OPPOSITE_SIDE:
        raise ValueError(f"未知边: {side_b!r}")
    seq_a = piece_a.teeth[side_a]
    seq_b = piece_b.teeth[side_b]
    length = len(seq_a)
    if len(seq_b) != length:
        raise ValueError("两条边长度不同，无法配对")

    reversed_b = tuple(reversed(seq_b))
    matched = 0
    missing: list[int] = []
    conflicts: list[int] = []
    for index, (ta, tb) in enumerate(zip(seq_a, reversed_b)):
        if ta is None or tb is None:
            missing.append(index)
            # 缺齿位不阻挡配对；题面把“全部匹配齿数”作为目标，通配位
            # 视为可匹配，计入匹配齿数。
            matched += 1
        elif ta == tb:
            matched += 1
        else:
            conflicts.append(index)

    markers_a = _offset_labels(piece_a, side_a)
    # 物理偏移 k 对应 b 侧序列的 length-k
    markers_b_phys: dict[int, list[object]] = {}
    for marker in piece_b.markers:
        if marker.side != side_b:
            continue
        phys = length - marker.offset
        markers_b_phys.setdefault(phys, []).append(marker.label)

    aligned = 0
    unexplained = 0
    label_conflict = False
    for offset in sorted(set(markers_a) | set(markers_b_phys)):
        labels_a = set(markers_a.get(offset, ()))
        labels_b = set(markers_b_phys.get(offset, ()))
        if labels_a and labels_b:
            if labels_a == labels_b:
                aligned += len(labels_a)
            else:
                label_conflict = True
                unexplained += len(labels_a ^ labels_b)
        else:
            unexplained += len(labels_a) + len(labels_b)

    return EdgePairResult(
        piece_a_id=piece_a.piece_id,
        side_a=side_a,
        piece_b_id=piece_b.piece_id,
        side_b=side_b,
        length=length,
        matched_teeth=matched,
        missing_positions=tuple(missing),
        conflicts=tuple(conflicts),
        aligned_markers=aligned,
        unexplained_markers=unexplained,
        compatible=not conflicts and not label_conflict,
        marker_continuous=unexplained == 0 and not label_conflict,
    )


def _offset_labels(piece: Piece, side: str) -> dict[int, list[object]]:
    out: dict[int, list[object]] = {}
    for marker in piece.markers:  # type: Marker
        if marker.side == side:
            out.setdefault(marker.offset, []).append(marker.label)
    return out
