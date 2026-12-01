"""整数网格几何：边段、翻面/旋转朝向、布局规范化。

世界坐标约定：x 轴向东，y 轴向北，碎片格子与边端点都在整数坐标上。
允许的整体运动只有平移与 0/90/180/270 度旋转；翻面（镜像）是每片
碎片自身的取证朝向选择，不属于消去假多解时的整体运动。

核心设计：齿形与横线 marker 先绑定到“格子边”的拓扑键
``(cell, direction)``，朝向变换只映射格子与边方向，再由变换后的格子
拓扑生成世界单位边段。这样齿值永远跟随同一条物理边，不会因旋转后
边段离开原包围盒而丢失或错位。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, NamedTuple, Optional, Sequence

from .model import Piece

# 四条格子边的方向：n=北边, s=南边, e=东边, w=西边
_DIRS = ("n", "s", "e", "w")
_NEIGHBOR = {
    "n": (0, 1),
    "s": (0, -1),
    "e": (1, 0),
    "w": (-1, 0),
}
# 旋转 90 度（逆时针）后边方向的置换
_ROT_DIR = {"n": "w", "w": "s", "s": "e", "e": "n"}
# 翻面（x -> -x）后边方向的置换
_FLIP_DIR = {"n": "n", "s": "s", "e": "w", "w": "e"}


class Segment(NamedTuple):
    """一条单位边段（端点按字典序归一）及其齿形与端点横线标记。"""

    p: tuple[int, int]
    q: tuple[int, int]
    tooth: Optional[int]
    # 每项为 (端点坐标, 横线 label)
    markers: tuple[tuple[tuple[int, int], object], ...]

    @property
    def edge_key(self) -> tuple[tuple[int, int], tuple[int, int]]:
        return self.p, self.q


def _rot_point(p: tuple[int, int], r: int) -> tuple[int, int]:
    x, y = p
    r %= 4
    if r == 0:
        return x, y
    if r == 1:
        return -y, x
    if r == 2:
        return -x, -y
    return y, -x


def _flip_point(p: tuple[int, int]) -> tuple[int, int]:
    x, y = p
    return -x, y


def _edge_endpoints(cell: tuple[int, int], direction: str
                    ) -> tuple[tuple[int, int], tuple[int, int]]:
    x, y = cell
    if direction == "n":
        return (x, y + 1), (x + 1, y + 1)
    if direction == "s":
        return (x, y), (x + 1, y)
    if direction == "w":
        return (x, y), (x, y + 1)
    return (x + 1, y), (x + 1, y + 1)  # e


def _local_edge_data(piece: Piece) -> dict[
    tuple[tuple[int, int], str],
    tuple[
        Optional[int],
        # 每项为 (端点次序 0/1, label)；次序按 _edge_endpoints 的 (p,q)。
        tuple[tuple[int, object], ...],
    ],
]:
    """把齿形与 marker 绑定到每条边界格子边的拓扑键上。"""
    w, h = piece.width, piece.height
    cells = piece.cells

    # marker: 世界局部点 -> labels
    point_labels: dict[tuple[int, int], list[object]] = {}
    for marker in piece.markers:
        k = marker.offset
        if marker.side == "north":
            pt = (k, h)
        elif marker.side == "east":
            pt = (w, h - k)
        elif marker.side == "south":
            pt = (w - k, 0)
        else:
            pt = (0, k)
        point_labels.setdefault(pt, []).append(marker.label)

    def markers_on(cell: tuple[int, int], direction: str
                   ) -> tuple[tuple[int, object], ...]:
        p, q = _edge_endpoints(cell, direction)
        out: list[tuple[int, object]] = []
        for label in point_labels.get(p, ()):
            out.append((0, label))
        for label in point_labels.get(q, ()):
            out.append((1, label))
        return tuple(sorted(set(out), key=lambda m: (m[0], str(m[1]))))

    def tooth_on(cell: tuple[int, int], direction: str) -> Optional[int]:
        x, y = cell
        if direction == "n" and y + 1 == h:
            return piece.teeth["north"][x]
        if direction == "s" and y == 0:
            return piece.teeth["south"][w - 1 - x]
        if direction == "w" and x == 0:
            return piece.teeth["west"][y]
        if direction == "e" and x + 1 == w:
            return piece.teeth["east"][h - 1 - y]
        return None

    data: dict[
        tuple[tuple[int, int], str],
        tuple[Optional[int], tuple[tuple[int, object], ...]],
    ] = {}
    for cell in sorted(cells):
        for direction in _DIRS:
            nx, ny = _NEIGHBOR[direction]
            if (cell[0] + nx, cell[1] + ny) in cells:
                continue  # 内部边，不是碎片边界
            data[(cell, direction)] = (
                tooth_on(cell, direction),
                markers_on(cell, direction),
            )
    return data


@dataclass(frozen=True, slots=True)
class OrientedPiece:
    """某片碎片在固定朝向下的局部几何（已平移回非负包围盒）。"""

    piece_id: str
    rotation: int       # 0..3
    flipped: bool
    cells: frozenset[tuple[int, int]]
    segments: tuple[Segment, ...]
    width: int
    height: int

    def signature(self) -> tuple:
        """朝向等价签名：格子数 + 平移归一后的边段内容（齿形/marker）。"""
        all_points = list(self.cells) + [
            pt for seg in self.segments for pt in (seg.p, seg.q)
        ]
        min_x = min(x for x, _ in all_points)
        min_y = min(y for _, y in all_points)

        def norm(pt: tuple[int, int]) -> tuple[int, int]:
            return pt[0] - min_x, pt[1] - min_y

        seg_part = tuple(
            sorted(
                (
                    tuple(sorted((norm(seg.p), norm(seg.q)))),
                    seg.tooth,
                    tuple(sorted(
                        ((norm(pt), label) for pt, label in seg.markers),
                        key=lambda m: (m[0], str(m[1])),
                    )),
                )
                for seg in self.segments
            )
        )
        return len(self.cells), seg_part


def orient_piece(piece: Piece, rotation: int = 0,
                 flipped: bool = False) -> OrientedPiece:
    """按翻面 + 90 度倍数旋转生成朝向几何，并把格子移回非负包围盒。"""
    if not isinstance(rotation, int) or isinstance(rotation, bool):
        raise TypeError("rotation 必须是整数")
    rotation %= 4
    edge_data = _local_edge_data(piece)

    def map_point(pt: tuple[int, int]) -> tuple[int, int]:
        pt = _flip_point(pt) if flipped else pt
        return _rot_point(pt, rotation)

    def map_dir(direction: str) -> str:
        if flipped:
            direction = _FLIP_DIR[direction]
        for _ in range(rotation):
            direction = _ROT_DIR[direction]
        return direction

    # 1. 变换格子并按格子包围盒平移回非负坐标
    cells_t = {map_point(c) for c in piece.cells}
    min_x = min(x for x, _ in cells_t)
    min_y = min(y for _, y in cells_t)

    def rebase(pt: tuple[int, int]) -> tuple[int, int]:
        return pt[0] - min_x, pt[1] - min_y

    cells = frozenset(rebase(pt) for pt in cells_t)

    # 2. 每条边界格子边映射到新方向，再生成世界边段；齿/marker 跟随。
    seg_dict: dict[
        tuple[tuple[int, int], tuple[int, int]],
        tuple[Optional[int], list[tuple[tuple[int, int], object]]],
    ] = {}
    for (cell, direction), (tooth, marks) in edge_data.items():
        new_cell = rebase(map_point(cell))
        new_dir = map_dir(direction)
        p, q = _edge_endpoints(new_cell, new_dir)
        key = tuple(sorted((p, q)))
        # 判断原边端点在变换后是否交换次序：直接变换原端点并与新 (p,q) 比。
        old_p, old_q = _edge_endpoints(cell, direction)
        mapped_p = rebase(map_point(old_p))
        endpoints = (p, q)
        # mapped_p 等于 p 则次序保持，等于 q 则端点交换。
        swap = mapped_p == q
        moved_marks = [
            (endpoints[1 - index] if swap else endpoints[index], label)
            for index, label in marks
        ]
        existing = seg_dict.get(key)
        if existing is None:
            seg_dict[key] = (tooth, list(moved_marks))
        else:
            # 角点 marker 可能随两条邻边各记一次，合并去重。
            existing[1].extend(moved_marks)

    segments = []
    for (p, q), (tooth, marks) in sorted(seg_dict.items()):
        unique_marks = tuple(sorted(
            set(marks), key=lambda m: (m[0], str(m[1]))))
        segments.append(Segment(p, q, tooth, unique_marks))

    cell_x = [x for x, _ in cells]
    cell_y = [y for _, y in cells]
    width = max(cell_x) - min(cell_x) + 1
    height = max(cell_y) - min(cell_y) + 1
    return OrientedPiece(piece.piece_id, rotation, flipped,
                         cells, tuple(segments), width, height)


def all_orientations(piece: Piece) -> tuple[OrientedPiece, ...]:
    """枚举 8 种朝向；签名完全等价的朝向只保留一个（结果顺序确定）。"""
    seen: dict[tuple, OrientedPiece] = {}
    order: list[tuple] = []
    for flipped in (False, True):
        for rotation in range(4):
            variant = orient_piece(piece, rotation, flipped)
            sig = variant.signature()
            if sig not in seen:
                seen[sig] = variant
                order.append(sig)
    return tuple(seen[sig] for sig in order)


def normalize_variants(
    variants: Iterable[OrientedPiece],
) -> tuple[OrientedPiece, ...]:
    """对一批朝向实例按完整签名去重（保持首次出现顺序）。"""
    seen: set[tuple] = set()
    out: list[OrientedPiece] = []
    for variant in variants:
        sig = variant.signature()
        if sig not in seen:
            seen.add(sig)
            out.append(variant)
    return tuple(out)


@dataclass(frozen=True, slots=True)
class PlacedPiece:
    """布局中一片已定位的碎片：朝向加平移量。"""

    piece_id: str
    rotation: int
    flipped: bool
    translation: tuple[int, int]
    cells: tuple[tuple[int, int], ...]
    segments: tuple[Segment, ...]

    @classmethod
    def place(cls, variant: OrientedPiece,
              translation: tuple[int, int]) -> "PlacedPiece":
        tx, ty = translation
        cells = tuple(sorted((x + tx, y + ty) for x, y in variant.cells))
        segs = tuple(
            Segment(
                (seg.p[0] + tx, seg.p[1] + ty),
                (seg.q[0] + tx, seg.q[1] + ty),
                seg.tooth,
                tuple(((pt[0] + tx, pt[1] + ty), label)
                      for pt, label in seg.markers),
            )
            for seg in variant.segments
        )
        return cls(variant.piece_id, variant.rotation, variant.flipped,
                   translation, cells, segs)


def _global_rotate(placed: PlacedPiece, r: int) -> PlacedPiece:
    def xform(pt: tuple[int, int]) -> tuple[int, int]:
        return _rot_point(pt, r)

    cells = tuple(sorted(xform(c) for c in placed.cells))
    segs = tuple(
        Segment(
            *sorted((xform(seg.p), xform(seg.q))),
            seg.tooth,
            tuple(sorted(
                ((xform(pt), label) for pt, label in seg.markers),
                key=lambda m: (m[0], str(m[1])),
            )),
        )
        for seg in placed.segments
    )
    return PlacedPiece(placed.piece_id, (placed.rotation + r) % 4,
                       placed.flipped, (0, 0), cells, segs)


def _rebase_layout(placed_list: Sequence[PlacedPiece]
                   ) -> tuple[PlacedPiece, ...]:
    all_pts = [
        pt
        for placed in placed_list
        for container in (placed.cells,
                          [v for seg in placed.segments
                           for v in (seg.p, seg.q)])
        for pt in container
    ]
    min_x = min(x for x, _ in all_pts)
    min_y = min(y for _, y in all_pts)

    def shift(pt: tuple[int, int]) -> tuple[int, int]:
        return pt[0] - min_x, pt[1] - min_y

    out = []
    for placed in placed_list:
        tx, ty = placed.translation
        cells = tuple(sorted(shift(c) for c in placed.cells))
        segs = tuple(
            Segment(
                shift(seg.p), shift(seg.q), seg.tooth,
                tuple((shift(pt), label) for pt, label in seg.markers),
            )
            for seg in placed.segments
        )
        out.append(PlacedPiece(placed.piece_id, placed.rotation,
                               placed.flipped, (tx - min_x, ty - min_y),
                               cells, segs))
    return tuple(out)


def canonical_layout_key(placed_list: Sequence[PlacedPiece]) -> tuple:
    """消去整体平移与直角旋转造成的假多解后的规范化指纹。

    对整体的四种旋转分别生成平移归一化布局，取字典序最小者。
    整体镜像不在允许运动内，因此不参与规范化（翻面差异会保留）。
    指纹只含每片最终的格子与边段内容，不含 rotation/flipped 参数：
    对称碎片用不同朝向参数得到相同世界几何时属于同一布局。
    """
    candidates = []
    for r in range(4):
        rotated = [_global_rotate(p, r) for p in placed_list]
        rebased = _rebase_layout(rotated)
        rebased = sorted(rebased, key=lambda p: p.piece_id)
        key = tuple(
            (
                p.piece_id,
                p.cells,
                tuple(
                    sorted(
                        (seg.p, seg.q, seg.tooth,
                         tuple(sorted(seg.markers,
                                      key=lambda m: (m[0], str(m[1])))))
                        for seg in p.segments
                    )
                ),
            )
            for p in rebased
        )
        candidates.append(key)
    return min(candidates)


@dataclass(frozen=True, slots=True)
class LayoutWitness:
    """可重画的布局见证：摆放结果、接缝与双目标评分。"""

    pieces: tuple[PlacedPiece, ...]
    # 每条接缝为 ((片号A, 片号B), (单位边段键, ...))
    seams: tuple[tuple[tuple[str, str],
                       tuple[tuple[tuple[int, int], tuple[int, int]], ...]], ...]
    matched_teeth: int
    unexplained_markers: int

    def canonical_key(self) -> tuple:
        return canonical_layout_key(self.pieces)
